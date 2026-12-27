//! Immutable completed candles for one instrument. No storage or UI dependencies.
#[derive(serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Market {
    pub source: String,
    pub symbol: String,
    pub timeframe: String,
}

impl Market {
    pub fn interval_ms(&self) -> Result<i64, &'static str> {
        let tf = &self.timeframe;
        let unit = match tf.as_bytes().last() {
            Some(b's') => 1_000,
            Some(b'm') => 60_000,
            Some(b'h') => 3_600_000,
            Some(b'd') => 86_400_000,
            Some(b'w') => 604_800_000,
            _ => return Err("unsupported timeframe"),
        };
        let count = &tf[..tf.len() - 1];
        if count.starts_with('0') || !count.bytes().all(|c| c.is_ascii_digit()) {
            return Err("invalid timeframe");
        }
        count
            .parse::<i64>()
            .ok()
            .and_then(|n| n.checked_mul(unit))
            .ok_or("invalid timeframe")
    }
}

#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bar {
    pub open_ms: i64,
    pub open: f64,
    pub high: f64,
    pub low: f64,
    pub close: f64,
    pub volume: f64,
}

/// Validate consecutive batches with one cursor. Unclosed rows are still validated,
/// but never contribute to the count or gap total of the published prefix.
pub struct BarSequence {
    interval: i64,
    as_of: i64,
    previous: Option<i64>,
    closed: usize,
    gaps: usize,
}

impl BarSequence {
    pub fn new(market: &Market, as_of: i64) -> Result<Self, &'static str> {
        if market.source.trim().is_empty() || market.symbol.trim().is_empty() {
            return Err("empty market identity");
        }
        Ok(Self {
            interval: market.interval_ms()?,
            as_of,
            previous: None,
            closed: 0,
            gaps: 0,
        })
    }
    pub fn check(&mut self, bar: &Bar) -> Result<bool, &'static str> {
        if bar.open_ms < 0 || bar.open_ms % self.interval != 0 {
            return Err("misaligned UTC timestamp");
        }
        if self.previous.is_some_and(|last| bar.open_ms <= last) {
            return Err("duplicate or out-of-order timestamp");
        }
        if ![bar.open, bar.high, bar.low, bar.close, bar.volume]
            .iter()
            .all(|v| v.is_finite())
            || bar.low <= 0.
            || bar.low > bar.open.min(bar.close)
            || bar.high < bar.open.max(bar.close)
            || bar.volume < 0.
        {
            return Err("invalid OHLCV");
        }
        let closed = bar.open_ms <= self.as_of.saturating_sub(self.interval);
        if closed {
            self.closed += 1;
            if self
                .previous
                .is_some_and(|last| bar.open_ms - last != self.interval)
            {
                self.gaps += 1;
            }
        }
        self.previous = Some(bar.open_ms);
        Ok(closed)
    }
    pub fn closed(&self) -> usize {
        self.closed
    }
}

#[derive(Debug)]
pub struct History {
    market: Market,
    bars: Vec<Bar>,
    gaps: usize,
}

impl History {
    pub fn completed(
        market: Market,
        mut bars: Vec<Bar>,
        as_of_ms: i64,
    ) -> Result<Self, &'static str> {
        let mut sequence = BarSequence::new(&market, as_of_ms)?;
        for bar in &bars {
            sequence.check(bar)?;
        }
        if sequence.closed == 0 {
            return Err("no closed bars available");
        }
        bars.truncate(sequence.closed);
        Ok(Self {
            market,
            bars,
            gaps: sequence.gaps,
        })
    }
    pub fn market(&self) -> &Market {
        &self.market
    }
    pub fn bars(&self) -> &[Bar] {
        &self.bars
    }
    pub fn gaps(&self) -> usize {
        self.gaps
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn history(minutes: &[i64]) -> Result<History, &'static str> {
        let market = Market {
            source: "fixture".into(),
            symbol: "A/B".into(),
            timeframe: "1m".into(),
        };
        let bars = minutes
            .iter()
            .map(|i| Bar {
                open_ms: i * 60_000,
                open: 1.,
                high: 2.,
                low: 1.,
                close: 2.,
                volume: 0.,
            })
            .collect();
        History::completed(market, bars, 240_000)
    }
    #[test]
    fn only_complete_bars_and_visible_gaps() {
        let h = history(&[0, 1, 3, 4, 9]).unwrap();
        assert_eq!(h.bars().len(), 3);
        assert_eq!(h.gaps(), 1);
        assert!(history(&[4]).is_err());
    }
    #[test]
    fn rejects_out_of_order_and_duplicate_input() {
        assert!(history(&[1, 0]).is_err());
        assert!(history(&[1, 1]).is_err());
    }
    #[test]
    fn rejects_bad_prices_and_misaligned_bars() {
        let h = history(&[0]).unwrap();
        let b = h.bars[0];
        for bad in [
            Bar { open_ms: 1, ..b },
            Bar { high: 0., ..b },
            Bar {
                close: f64::NAN,
                ..b
            },
        ] {
            assert!(History::completed(h.market.clone(), vec![bad], 120_000).is_err());
        }
    }
}
