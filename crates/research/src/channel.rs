use crate::{Product, Side, Specification, Strategy, StrategyId, strategy::Lines};
use qc_execution::Intent;
use qc_market_data::Bar;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;

/// Monotone queues retain only possible future extrema, including across checkpoints.
#[derive(Default, Serialize, Deserialize)]
struct Bounds {
    high: VecDeque<(usize, f64)>,
    low: VecDeque<(usize, f64)>,
}
impl Bounds {
    fn previous(&mut self, i: usize, n: usize, high: f64, low: f64) -> Option<(f64, f64)> {
        let levels = if i < n {
            None
        } else {
            Some((self.high.front()?.1, self.low.front()?.1))
        };
        while self.high.back().is_some_and(|v| v.1 <= high) {
            self.high.pop_back();
        }
        while self.low.back().is_some_and(|v| v.1 >= low) {
            self.low.pop_back();
        }
        self.high.push_back((i, high));
        self.low.push_back((i, low));
        for q in [&mut self.high, &mut self.low] {
            while q.front().is_some_and(|v| v.0 + n <= i) {
                q.pop_front();
            }
        }
        levels
    }
}
#[derive(Serialize, Deserialize)]
pub(super) struct Channel {
    spec: Specification,
    entry: Bounds,
    exit: Bounds,
    period: usize,
    short: usize,
    i: usize,
}
impl Channel {
    pub fn new(spec: Specification, interval: i64) -> Result<Self, &'static str> {
        let days = spec.id == StrategyId::PaperTradingRangeBreakout;
        if days && (interval < 60000 || interval % 60000 != 0 || 86_400_000 % interval != 0) {
            return Err("timeframe must divide a UTC day");
        }
        let size = if days {
            (86_400_000 / interval) as usize
        } else {
            1
        };
        Ok(Self {
            spec,
            entry: Bounds::default(),
            exit: Bounds::default(),
            period: size * spec.breakout.lookback,
            short: if days {
                size * spec.breakout.exit_days
            } else {
                1
            },
            i: 0,
        })
    }
}
impl Strategy for Channel {
    fn on_close(&mut self, b: &Bar, q: f64) -> Result<(Lines, Option<Intent>), &'static str> {
        let i = self.i;
        self.i += 1;
        let range = self.spec.id == StrategyId::PaperTradingRangeBreakout;
        let levels = if range {
            self.entry.previous(i, self.period, b.close, b.close)
        } else {
            self.entry.previous(i, self.period, b.high, b.low)
        };
        let exit = if range {
            self.exit.previous(i, self.short, b.close, b.close)
        } else {
            levels
        };
        let (Some((hi, lo)), Some((eh, el))) = (levels, exit) else {
            return Ok(((None, None), None));
        };
        let p = self.spec.breakout;
        let long = q <= 0. && b.close > hi * (1. + p.buffer);
        let short =
            q >= 0. && b.close < lo * (1. - p.buffer) && self.spec.model.product != Product::Spot;
        let signal = if long || short {
            if range {
                Some(Intent::Target(if long { p.exposure } else { -p.exposure }))
            } else {
                self.spec.model.signal(
                    if long { Side::Buy } else { Side::Sell },
                    b.close,
                    None,
                    self.spec.settings.quantity,
                )
            }
        } else if (q > 0. && b.close < el) || (q < 0. && b.close > eh) {
            Some(if range {
                Intent::Target(0.)
            } else {
                Intent::Exit
            })
        } else {
            None
        };
        Ok(((Some(hi), Some(lo)), signal))
    }
}
