//! Chart lines and crossover decisions consume the same indicator samples.
mod channel;
mod model;
mod params;
mod smc;
mod system;
pub use model::{Model, Sizing};
pub use params::{Field, Inputs, parameters};
pub use smc::{Bias, EntryMode, Kind, Mark, SmcSettings};
mod strategy;
pub use qc_execution::{Fill, Product, Reason, Side};
pub use qc_indicators::Average;
use qc_market_data::History;
use serde::{Deserialize, Serialize};
pub use strategy::{Breakout, Runner, Specification, Strategy, StrategyId, catalogue};

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Settings {
    pub fast: usize,
    pub slow: usize,
    pub cash: f64,
    pub quantity: f64,
    pub fee: f64,
    pub slippage: f64,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            fast: 10,
            slow: 30,
            cash: 100_000.,
            quantity: 0.1,
            fee: 0.0005,
            slippage: 0.0005,
        }
    }
}

pub struct Replay {
    pub marks: Vec<Mark>,
    pub fills: Vec<Fill>,
    pub equity: f64,
    pub max_drawdown: f64,
    pub fees: f64,
    pub funding: f64,
    pub liquidations: usize,
    pub quantity: f64,
    pub cash: f64,
    pub average_price: f64,
    pub fast: Vec<f64>,
    pub slow: Vec<f64>,
}

pub fn run_spot(history: &History, s: Settings) -> Result<Replay, &'static str> {
    run(history, s, Model::default())
}

pub fn run(history: &History, s: Settings, model: Model) -> Result<Replay, &'static str> {
    run_spec(history, Specification::cross(s, model))
}

pub fn run_spec(history: &History, spec: Specification) -> Result<Replay, &'static str> {
    let mut runner = Runner::for_interval(spec, history.market().interval_ms()?)?;
    let mut fast_line = Vec::with_capacity(history.bars().len());
    let mut slow_line = Vec::with_capacity(history.bars().len());
    let mut marks = Vec::new();
    for bar in history.bars() {
        let (a, b) = runner.advance(bar, true)?;
        marks.extend_from_slice(runner.marks());
        fast_line.push(a.unwrap_or(f64::NAN));
        slow_line.push(b.unwrap_or(f64::NAN));
    }
    let report = runner.finish();
    Ok(Replay {
        marks,
        fills: report.fills,
        equity: report.equity,
        max_drawdown: report.max_drawdown,
        fees: report.fees,
        funding: report.funding,
        liquidations: report.liquidations,
        quantity: report.quantity,
        cash: report.cash,
        average_price: report.average,
        fast: fast_line,
        slow: slow_line,
    })
}

/// HTTP and CLI expose the same names, defaults and bounds as the desktop editor.
pub fn directory() -> Vec<serde_json::Value> {
    catalogue()
        .iter()
        .map(|d| {
            let mut item = serde_json::json!(d);
            item["perpetual_only"] = d.id.perpetual_only().into();
            if !d.id.classic() {
                item["parameters"] = serde_json::json!(parameters(d.id));
                item["parameter_group"] = if d.id == StrategyId::SmcStructure {
                    "smc"
                } else {
                    "inputs"
                }
                .into();
                item["uses_quantity"] = d.id.fixed_quantity().into();
            }
            item
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use qc_market_data::{Bar, Market};
    fn sample() -> History {
        let prices = [4., 3., 2., 5., 6., 1., 2., 7.];
        let bars = prices
            .iter()
            .enumerate()
            .map(|(i, &x)| Bar {
                open_ms: i as i64 * 60000,
                open: x,
                high: x,
                low: x,
                close: x,
                volume: 0.,
            })
            .collect();
        History::completed(
            Market {
                source: "test".into(),
                symbol: "A/B".into(),
                timeframe: "1m".into(),
            },
            bars,
            i64::MAX,
        )
        .unwrap()
    }
    #[test]
    fn next_open_sizing_and_no_phantom_last_fill() {
        let s = Settings {
            fast: 2,
            slow: 3,
            cash: 12.,
            quantity: 10.,
            fee: 0.,
            slippage: 0.,
        };
        let r = run_spot(&sample(), s).unwrap();
        assert_eq!(r.fills.len(), 2);
        assert_eq!(
            (r.fills[0].index, r.fills[0].quantity, r.fills[0].price),
            (4, 2., 6.)
        );
        assert_eq!((r.fills[1].index, r.fills[1].side), (6, Side::Sell));
        assert_eq!(r.equity, 4.);
        assert!((r.max_drawdown - 10. / 12.).abs() < 1e-12);
    }
    #[test]
    fn fees_and_slippage_reduce_equity() {
        let s = Settings {
            fast: 2,
            slow: 3,
            cash: 100.,
            quantity: 1.,
            fee: 0.01,
            slippage: 0.01,
        };
        let r = run_spot(&sample(), s).unwrap();
        assert!((r.equity - (100. - 6.06 * 1.01 + 1.98 * 0.99)).abs() < 1e-9);
        assert!(run_spot(&sample(), Settings { slow: 2, ..s }).is_err());
    }
}
