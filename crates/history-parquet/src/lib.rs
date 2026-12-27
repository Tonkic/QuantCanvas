//! Typed history adapter. Never infer identity from the lossy partition path.
mod write;
use parquet::{
    basic::{ConvertedType, LogicalType, TimeUnit},
    column::reader::ColumnReaderImpl,
    data_type::{ByteArrayType, DataType, DoubleType, Int64Type},
    file::reader::{FileReader, RowGroupReader, SerializedFileReader},
};
use qc_market_data::{Bar, BarSequence, History, Market};
use std::{error::Error, fs::File, path::Path};
pub use write::save_recent;

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const BATCH: usize = 4096;
const COLUMNS: [&str; 9] = [
    "timestamp",
    "source",
    "symbol",
    "timeframe",
    "open",
    "high",
    "low",
    "close",
    "volume",
];

struct Column<T: DataType> {
    reader: ColumnReaderImpl<T>,
    values: Vec<T::T>,
    levels: Vec<i16>,
}

impl<T: DataType> Column<T> {
    fn new(group: &dyn RowGroupReader, index: usize) -> Result<Self> {
        let reader = T::get_column_reader(group.get_column_reader(index)?)
            .ok_or("wrong Parquet physical type")?;
        Ok(Self {
            reader,
            values: Vec::new(),
            levels: Vec::new(),
        })
    }

    fn read(&mut self, n: usize) -> Result<&[T::T]> {
        self.levels.clear();
        self.values.clear();
        let (records, values, _) =
            self.reader
                .read_records(n, Some(&mut self.levels), None, &mut self.values)?;
        if records != n || values != n || self.values.len() != n {
            return Err("null or incomplete Parquet column".into());
        }
        Ok(&self.values)
    }
}

// Market strings are dictionary encoded in the usual case. Compare bytes instead of
// allocating three Strings per row. Do not assume metadata statistics are trustworthy.
fn constant_text(group: &dyn RowGroupReader, index: usize, rows: usize) -> Result<String> {
    let mut column = Column::<ByteArrayType>::new(group, index)?;
    let mut expected = None;
    for start in (0..rows).step_by(BATCH) {
        let values = column.read((rows - start).min(BATCH))?;
        let text = match &expected {
            Some(text) => text,
            None => expected.insert(values[0].as_utf8()?.to_owned()),
        };
        if values.iter().any(|v| v.data() != text.as_bytes()) {
            return Err("partition contains more than one market".into());
        }
    }
    expected.ok_or_else(|| "empty row group".into())
}

struct Archive {
    reader: SerializedFileReader<File>,
    offset: usize,
    count: usize,
}
impl Archive {
    fn open(path: &Path) -> Result<Self> {
        let reader = SerializedFileReader::new(File::open(path)?)?;
        let meta = reader.metadata().file_metadata();
        let schema = meta
            .key_value_metadata()
            .and_then(|pairs| pairs.iter().find(|item| item.key == "quantcanvas.schema"))
            .and_then(|item| item.value.as_deref());
        let offset = match schema {
            Some("market-bars-v1") => 0,
            Some("market-bars-v2") => 1,
            _ => return Err("expected QuantCanvas market-bars-v1 or market-bars-v2".into()),
        };
        let columns = meta.schema_descr().columns();
        let names = COLUMNS
            .into_iter()
            .filter(|c| offset == 1 || *c != "source");
        if columns.iter().map(|c| c.name()).ne(names)
            || columns
                .iter()
                .any(|c| c.max_rep_level() != 0 || c.max_def_level() > 1)
            || columns[0].converted_type() != ConvertedType::TIMESTAMP_MILLIS
            // The legacy converted type loses the local/UTC distinction. Older
            // writers may omit the logical type; TIMESTAMP_MILLIS alone means UTC.
            || !matches!(
                columns[0].logical_type_ref(),
                None | Some(LogicalType::Timestamp {
                    is_adjusted_to_u_t_c: true,
                    unit: TimeUnit::MILLIS,
                })
            )
            || columns[1..3 + offset]
                .iter()
                .any(|c| c.converted_type() != ConvertedType::UTF8)
        {
            return Err("unexpected Parquet columns or time units".into());
        }
        let count = meta.num_rows();
        if !(1..=2_000_000).contains(&count) {
            return Err("expected 1 to 2,000,000 rows".into());
        }
        Ok(Self {
            reader,
            offset,
            count: count as usize,
        })
    }

    fn read(&self, mut visit: impl FnMut(&Market, Bar) -> Result<()>) -> Result<Market> {
        let mut market = None;
        let mut seen = 0;
        for idx in 0..self.reader.num_row_groups() {
            let group = self.reader.get_row_group(idx)?;
            let group = group.as_ref();
            let n = usize::try_from(group.metadata().num_rows())?;
            if n == 0 {
                continue;
            }
            if n > self.count - seen {
                return Err("inconsistent row count".into());
            }
            let offset = self.offset;
            let identity = Market {
                source: if offset == 1 {
                    constant_text(group, 1, n)?
                } else {
                    "unknown (v1)".into()
                },
                symbol: constant_text(group, 1 + offset, n)?,
                timeframe: constant_text(group, 2 + offset, n)?,
            };
            if market.as_ref().is_some_and(|m| m != &identity) {
                return Err("partition contains more than one market".into());
            }
            let id = market.get_or_insert(identity);
            let mut times = Column::<Int64Type>::new(group, 0)?;
            let mut open = Column::<DoubleType>::new(group, 3 + offset)?;
            let mut high = Column::<DoubleType>::new(group, 4 + offset)?;
            let mut low = Column::<DoubleType>::new(group, 5 + offset)?;
            let mut close = Column::<DoubleType>::new(group, 6 + offset)?;
            let mut volume = Column::<DoubleType>::new(group, 7 + offset)?;
            for start in (0..n).step_by(BATCH) {
                let size = (n - start).min(BATCH);
                let timestamps = times.read(size)?;
                let opens = open.read(size)?;
                let highs = high.read(size)?;
                let lows = low.read(size)?;
                let closes = close.read(size)?;
                let volumes = volume.read(size)?;
                for i in 0..size {
                    visit(
                        id,
                        Bar {
                            open_ms: timestamps[i],
                            open: opens[i],
                            high: highs[i],
                            low: lows[i],
                            close: closes[i],
                            volume: volumes[i],
                        },
                    )?;
                }
            }
            seen += n;
        }
        if seen != self.count {
            return Err("incomplete partition".into());
        }
        market.ok_or_else(|| "empty partition".into())
    }
}

/// Desktop charts need the entire timeline for arbitrary panning.
pub fn load(path: &Path, as_of_ms: i64) -> Result<History> {
    let archive = Archive::open(path)?;
    let mut bars = Vec::with_capacity(archive.count);
    let market = archive.read(|_, bar| {
        bars.push(bar);
        Ok(())
    })?;
    Ok(History::completed(market, bars, as_of_ms)?)
}

/// Deliver closed bars in order with bounded working buffers. Consumers must discard
/// their provisional result on error: even rows outside a requested page are checked.
pub fn scan(
    path: &Path,
    as_of_ms: i64,
    mut visit: impl FnMut(&Bar) -> std::result::Result<(), &'static str>,
) -> Result<Market> {
    let mut sequence = None;
    let market = Archive::open(path)?.read(|m, b| {
        let validator = match &mut sequence {
            Some(v) => v,
            None => sequence.insert(BarSequence::new(m, as_of_ms)?),
        };
        if validator.check(&b)? {
            visit(&b)?;
        }
        Ok(())
    })?;
    if sequence.is_none_or(|v| v.closed() == 0) {
        return Err("no closed bars available".into());
    }
    Ok(market)
}
