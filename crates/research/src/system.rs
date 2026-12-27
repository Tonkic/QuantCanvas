//! Stateful single-market systems. Store rolling inputs, not the complete backtest.
use crate::{
    Kind, Mark, Product, Side, Specification, Strategy, StrategyId, StrategyId::*, params::Values,
    strategy::Lines,
};
use qc_execution::{Bracket, Intent, Size};
use qc_indicators::window::*;
use qc_market_data::Bar;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
mod allocation;
mod intraday;
mod technical;
mod trend;

fn direction(x: f64) -> i8 {
    if x > 0. {
        1
    } else if x < 0. {
        -1
    } else {
        0
    }
}
fn avg_volume(b: &[Bar], n: usize) -> f64 {
    b[b.len() - n - 1..b.len() - 1]
        .iter()
        .map(|a| a.volume)
        .sum::<f64>()
        / n as f64
}
#[derive(Default, Serialize, Deserialize)]
struct State {
    relation: i8,
    squeeze: bool,
    above: bool,
    below: bool,
    previous: Option<f64>,
    entry: Option<f64>,
    active: bool,
    held: usize,
    session: Option<i64>,
    open: f64,
    range: Option<(f64, f64)>,
    session_count: usize,
    traded: bool,
    pv: f64,
    volume: f64,
    previous_vwap: Option<f64>,
    scores: VecDeque<f64>,
    offset: f64,
}
#[derive(Serialize, Deserialize)]
pub(crate) struct System {
    id: StrategyId,
    p: Values,
    quantity: f64,
    short: bool,
    limit: usize,
    count: usize,
    bars: VecDeque<Bar>,
    closes: VecDeque<f64>,
    per_day: usize,
    state: State,
    #[serde(skip)]
    lines: Lines,
    #[serde(skip)]
    pub marks: Vec<Mark>,
}
impl System {
    pub fn new(spec: Specification, interval: i64) -> Result<Self, &'static str> {
        let id = spec.id;
        let p = Values::new(id, spec.inputs);
        if interval <= 0 {
            return Err("invalid timeframe");
        }
        let per_day = (86_400_000 / interval) as usize;
        let limit = match id {
            AdxRsi | IchimokuCloud | BbKeltnerSqueeze | ObvRsiBreakout => {
                technical::length(id, &p)?
            }
            DynamicMacdTrend
            | KeltnerProfitRunner
            | DonchianAtrTrend
            | AbrahamAtrTrend
            | SmaAtrTrailing
            | PerpetualRegimeMomentum => trend::length(id, &p)?,
            MultiTrendVolTarget | PaperTimeSeriesMomentum | PaperFuturesTimeSeriesMomentum => {
                allocation::length(id, &p, interval, per_day)?
            }
            _ => intraday::length(id, &p)?,
        };
        let short = spec.model.product != Product::Spot
            && (!crate::parameters(id)
                .iter()
                .any(|f| f.name == "enable_short")
                || p.flag("enable_short"));
        Ok(Self {
            id,
            p,
            short,
            quantity: spec.settings.quantity,
            limit,
            count: 0,
            bars: VecDeque::new(),
            closes: VecDeque::new(),
            per_day,
            state: State::default(),
            lines: (None, None),
            marks: vec![],
        })
    }
    fn entry(&self, d: i8, bracket: Option<Bracket>, risk: bool) -> Option<Intent> {
        if d == 0
            || (d < 0 && !self.short)
            || bracket.is_some_and(|b| b.stop <= 0. || b.target.is_some_and(|t| t <= 0.))
        {
            return None;
        }
        Some(Intent::Enter {
            side: if d > 0 { Side::Buy } else { Side::Sell },
            size: if risk {
                Size::Risk(0.01)
            } else {
                Size::Units(self.quantity)
            },
            bracket,
        })
    }
    fn order(&self, d: i8, c: f64, vol: f64) -> Option<Intent> {
        if vol <= 0. {
            return None;
        }
        let k = f64::from(d) * vol;
        self.entry(
            d,
            Some(Bracket {
                stop: c - k * self.p.v("stop_atr"),
                target: Some(c + k * self.p.v("target_atr")),
            }),
            self.p.flag("risk_sizing") || self.id == PerpetualRegimeMomentum,
        )
    }
    fn target(&self, d: i8) -> Option<Intent> {
        (d > 0 || d < 0 && self.short)
            .then(|| Intent::Target(f64::from(d) * self.p.v("maximum_exposure")))
    }
}
impl Strategy for System {
    fn on_close(&mut self, b: &Bar, q: f64) -> Result<(Lines, Option<Intent>), &'static str> {
        self.count += 1;
        self.marks.clear();
        self.lines = (None, None);
        if matches!(
            self.id,
            MultiTrendVolTarget | PaperTimeSeriesMomentum | PaperFuturesTimeSeriesMomentum
        ) {
            return Ok(((None, None), self.allocate(b.close)));
        }
        if self.bars.len() == self.limit {
            self.bars.pop_front();
        }
        self.bars.push_back(*b);
        let signal = match self.id {
            AdxRsi | IchimokuCloud | BbKeltnerSqueeze | ObvRsiBreakout => self.technical(q),
            DynamicMacdTrend
            | KeltnerProfitRunner
            | DonchianAtrTrend
            | AbrahamAtrTrend
            | SmaAtrTrailing
            | PerpetualRegimeMomentum => self.trend(q),
            _ => self.intraday(q),
        };
        if [self.lines.0, self.lines.1]
            .into_iter()
            .flatten()
            .any(|v| !v.is_finite())
        {
            return Err("indicator overflow");
        }
        Ok((self.lines, signal))
    }
}
