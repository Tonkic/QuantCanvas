use super::{Archive, Result, scan};
use parquet::{
    basic::Compression,
    data_type::{ByteArray, ByteArrayType, DoubleType, Int64Type},
    file::{metadata::KeyValue, properties::WriterProperties, writer::SerializedFileWriter},
    schema::parser::parse_message_type,
};
use qc_market_data::{Bar, BarSequence, History, Market};
use std::{
    fs::{self, File},
    io::Write,
    path::{Path, PathBuf},
};

const SCHEMA: &str = "message bars {
    REQUIRED INT64 timestamp (TIMESTAMP(MILLIS,true));
    REQUIRED BINARY source (UTF8);
    REQUIRED BINARY symbol (UTF8);
    REQUIRED BINARY timeframe (UTF8);
    REQUIRED DOUBLE open;
    REQUIRED DOUBLE high;
    REQUIRED DOUBLE low;
    REQUIRED DOUBLE close;
    REQUIRED DOUBLE volume;
}";

fn write(file: &mut File, m: &Market, bars: &[Bar]) -> Result<()> {
    let props = WriterProperties::builder()
        .set_compression(Compression::ZSTD(Default::default()))
        .set_key_value_metadata(Some(vec![KeyValue::new(
            "quantcanvas.schema".to_string(),
            "market-bars-v2".to_string(),
        )]))
        .build();
    let mut writer =
        SerializedFileWriter::new(file, parse_message_type(SCHEMA)?.into(), props.into())?;
    for rows in bars.chunks(32768) {
        let mut group = writer.next_row_group()?;
        let mut col = group.next_column()?.ok_or("missing timestamp")?;
        let times: Vec<_> = rows.iter().map(|b| b.open_ms).collect();
        col.typed::<Int64Type>().write_batch(&times, None, None)?;
        col.close()?;
        for text in [&m.source, &m.symbol, &m.timeframe] {
            let mut col = group.next_column()?.ok_or("missing market")?;
            let values = vec![ByteArray::from(text.as_str()); rows.len()];
            col.typed::<ByteArrayType>()
                .write_batch(&values, None, None)?;
            col.close()?;
        }
        let mut values = Vec::with_capacity(rows.len());
        for idx in 0..5 {
            values.clear();
            values.extend(
                rows.iter()
                    .map(|b| [b.open, b.high, b.low, b.close, b.volume][idx]),
            );
            let mut col = group.next_column()?.ok_or("missing OHLCV")?;
            col.typed::<DoubleType>().write_batch(&values, None, None)?;
            col.close()?;
        }
        group.close()?;
    }
    writer.close()?;
    Ok(())
}

fn directory(root: &Path, m: &Market) -> Result<PathBuf> {
    let safe =
        |s: &str| !s.is_empty() && s.len() <= 32 && s.bytes().all(|c| c.is_ascii_alphanumeric());
    let (base, quote) = m.symbol.split_once('/').ok_or("invalid pair")?;
    if ![m.source.as_str(), base, quote, m.timeframe.as_str()]
        .into_iter()
        .all(safe)
    {
        return Err("invalid partition key".into());
    }
    fs::create_dir_all(root)?;
    let root = root.canonicalize()?;
    let mut path = root.clone();
    for part in [
        format!("source={}", m.source),
        format!("symbol={base}-{quote}"),
        format!("timeframe={}", m.timeframe),
    ] {
        path.push(part);
        if !path.try_exists()? {
            fs::create_dir(&path)?;
        }
        if path.canonicalize()? != path || !path.starts_with(&root) {
            return Err("redirected partition".into());
        }
    }
    Ok(path)
}

/// Merge a verified public window. Revisions require explicit review, not last-writer-wins.
pub fn save_recent(root: &Path, history: &History, now: i64) -> Result<usize> {
    let m = history.market();
    let dir = directory(root, m)?;
    let target = dir.join("bars.parquet");
    let lock_path = dir.join("bars.lock");
    for path in [&target, &lock_path] {
        if path.symlink_metadata().is_ok_and(|v| !v.is_file()) {
            return Err("not a regular partition file".into());
        }
    }
    let mut lock = File::options()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(lock_path)?;
    lock.try_lock()?;
    if lock.metadata()?.len() == 0 {
        lock.write_all(&[0])?;
    }
    let mut new = history.bars().iter().copied().peekable();
    let mut bars = Vec::new();
    let mut count = 0;
    if target.try_exists()? {
        let archive = Archive::open(&target)?;
        count = archive.count;
        bars.reserve(count + new.len());
        let mut sequence = BarSequence::new(m, now)?;
        archive.read(|id, b| {
            if id != m || !sequence.check(&b)? {
                return Err("incompatible partition or unclosed bar".into());
            }
            while new.peek().is_some_and(|v| v.open_ms < b.open_ms) {
                bars.push(new.next().unwrap());
            }
            if new.peek().is_some_and(|v| v.open_ms == b.open_ms) && new.next() != Some(b) {
                return Err("conflicting candle; original preserved".into());
            }
            bars.push(b);
            Ok(())
        })?;
    }
    bars.extend(new);
    if bars.len() == count {
        return Ok(0);
    }
    if bars.len() > 2_000_000 {
        return Err("partition exceeds 2,000,000 rows".into());
    }
    let mut tmp = tempfile::NamedTempFile::new_in(&dir)?;
    write(tmp.as_file_mut(), m, &bars)?;
    tmp.as_file().sync_all()?;
    let mut expected = bars.iter();
    let identity = scan(tmp.path(), now, |b| {
        if expected.next() != Some(b) {
            return Err("roundtrip mismatch");
        }
        Ok(())
    })?;
    if identity != *m || expected.next().is_some() {
        return Err("incomplete partition".into());
    }
    tmp.persist(target)?;
    Ok(bars.len() - count)
}

#[cfg(test)]
mod tests {
    use super::*;
    const NOW: i64 = 3_000_000_000;
    fn sample(minutes: impl IntoIterator<Item = i64>, price: f64) -> History {
        let m = Market {
            source: "fixture".into(),
            symbol: "BTC/USD".into(),
            timeframe: "1m".into(),
        };
        let bars = minutes
            .into_iter()
            .map(|n| Bar {
                open_ms: n * 60000,
                open: price,
                high: price,
                low: price,
                close: price,
                volume: 1.,
            })
            .collect();
        History::completed(m, bars, NOW).unwrap()
    }
    #[test]
    fn merges_across_groups_and_rejects_conflicts_without_replacing_original() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path();
        let old = sample((0..32769).filter(|n| *n != 4), 10.);
        assert_eq!(save_recent(root, &old, NOW).unwrap(), 32768);
        let window = sample([4, 32768, 32769], 10.);
        assert_eq!(save_recent(root, &window, NOW).unwrap(), 2);
        assert_eq!(save_recent(root, &window, NOW).unwrap(), 0);
        let path = directory(root, old.market()).unwrap().join("bars.parquet");
        let original = fs::read(&path).unwrap();
        assert!(save_recent(root, &sample([32769, 32770], 12.), NOW).is_err());
        assert_eq!(original, fs::read(&path).unwrap());
        let h = crate::load(&path, NOW).unwrap();
        assert_eq!(h.bars().len(), 32770);
        assert_eq!(h.gaps(), 0);
    }
    #[test]
    fn unclosed_input_is_not_published() {
        let temp = tempfile::tempdir().unwrap();
        let h = sample([1, 2], 2.);
        assert!(save_recent(temp.path(), &h, 120000).is_err());
        assert!(
            !directory(temp.path(), h.market())
                .unwrap()
                .join("bars.parquet")
                .exists()
        );
    }
}
