//! Streaming indicators. Warm-up is explicit; the chart and strategy share each output.
use qc_market_data::Bar;
use std::collections::VecDeque;

#[derive(serde::Serialize, serde::Deserialize, Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Average {
    #[default]
    Simple,
    Exponential,
}
impl Average {
    pub fn name(self) -> &'static str {
        match self {
            Self::Simple => "SMA",
            Self::Exponential => "EMA",
        }
    }
}

#[derive(serde::Serialize, serde::Deserialize)]
pub struct MovingAverage {
    kind: Average,
    period: usize,
    window: VecDeque<f64>,
    value: f64,
    updates: usize,
}
impl MovingAverage {
    pub fn new(kind: Average, period: usize) -> Result<Self, &'static str> {
        if !(1..=100_000).contains(&period) {
            return Err("invalid moving average period");
        }
        Ok(Self {
            kind,
            period,
            window: VecDeque::with_capacity(period),
            value: 0.,
            updates: 0,
        })
    }
    pub fn push(&mut self, price: f64) -> Option<f64> {
        self.updates += 1;
        let period = self.period as f64;
        if self.kind == Average::Exponential {
            if self.updates <= self.period {
                self.value += price;
                if self.updates < self.period {
                    return None;
                }
                self.value /= period;
            } else {
                self.value += (price - self.value) * 2. / (period + 1.);
            }
            return Some(self.value);
        }
        self.value += price;
        if self.window.len() == self.period {
            self.value -= self.window.pop_front().unwrap();
        }
        self.window.push_back(price);
        if self.window.len() < self.period {
            return None;
        }
        if (self.updates - 1).is_multiple_of(1024) {
            self.value = self.window.iter().sum();
        }
        Some(self.value / period)
    }
}

/// Wilder smoothing, seeded with the first `period` true ranges after the first close.
#[derive(serde::Serialize, serde::Deserialize)]
pub struct Atr {
    period: usize,
    previous: Option<f64>,
    count: usize,
    value: f64,
}
impl Atr {
    pub fn new(period: usize) -> Result<Self, &'static str> {
        if period == 0 {
            return Err("invalid ATR period");
        }
        Ok(Self {
            period,
            previous: None,
            count: 0,
            value: 0.,
        })
    }
    pub fn push(&mut self, bar: &Bar) -> Option<f64> {
        let previous = self.previous.replace(bar.close)?;
        let tr = bar.high.max(previous) - bar.low.min(previous);
        if self.count < self.period {
            self.value += tr;
            self.count += 1;
            if self.count < self.period {
                return None;
            }
            self.value /= self.period as f64;
        } else {
            self.value += (tr - self.value) / self.period as f64;
        }
        Some(self.value)
    }
}

pub mod studies;
pub mod window;
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn warmup_seed_and_rolling_outputs() {
        for (kind, last) in [(Average::Simple, 5.), (Average::Exponential, 6.)] {
            let mut ma = MovingAverage::new(kind, 3).unwrap();
            let got = [1., 2., 3., 10.].map(|x| ma.push(x));
            assert_eq!(got, [None, None, Some(2.), Some(last)]);
        }
        assert!(MovingAverage::new(Average::Simple, 0).is_err());
    }
    #[test]
    fn gap_is_included_in_true_range() {
        let mut atr = Atr::new(2).unwrap();
        let values = [10., 15., 16., 20.].map(|close| {
            atr.push(&Bar {
                open_ms: 0,
                open: close,
                high: close + 1.,
                low: close - 1.,
                close,
                volume: 1.,
            })
        });
        assert_eq!(values, [None, None, Some(4.), Some(4.5)]);
    }
}
