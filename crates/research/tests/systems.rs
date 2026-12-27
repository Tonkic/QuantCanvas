use qc_execution::{Bracket, Intent, Side, Size};
use qc_market_data::Bar;
use qc_research::{
    Bias, EntryMode, Kind, Product, Runner, SmcSettings, Specification, StrategyId, catalogue,
    directory,
};
fn bar(i: usize, row: [f64; 4]) -> Bar {
    let [open, high, low, close] = row;
    Bar {
        open_ms: i as i64 * 60000,
        open,
        high,
        low,
        close,
        volume: 1.,
    }
}
fn smc() -> Specification {
    Specification {
        id: StrategyId::SmcStructure,
        smc: SmcSettings {
            swing_length: 1,
            setup_window: 4,
            atr_period: 2,
            displacement_atr: 0.1,
            ..Default::default()
        },
        ..Default::default()
    }
}
const SETUP: [[f64; 4]; 6] = [
    [9., 10., 8.5, 9.5],
    [9.5, 12., 8., 11.],
    [11., 15., 11., 14.],
    [14., 14.5, 10., 11.],
    [11., 13., 7.5, 9.],
    [14.7, 16.5, 14.6, 16.],
];
#[test]
fn structure_entries_confirm_on_close_and_fill_next_open() {
    let mut r = Runner::for_interval(smc(), 60000).unwrap();
    let mut marks = vec![];
    for (i, row) in SETUP.into_iter().enumerate() {
        r.advance(&bar(i, row), true).unwrap();
        marks.extend_from_slice(r.marks());
        if i < 5 {
            assert!(r.pending().is_none())
        }
    }
    for k in [
        Kind::Swing,
        Kind::Fvg,
        Kind::Bos,
        Kind::LiquiditySweep,
        Kind::OrderBlock,
        Kind::ValueZone,
    ] {
        assert!(marks.iter().any(|m| m.kind == k));
    }
    assert!(marks.iter().all(|m| m.index >= m.origin));
    assert!(r.report().fills.is_empty());
    assert!(matches!(
        r.pending(),
        Some(Intent::Enter {
            side: Side::Buy,
            size: Size::Risk(_),
            bracket: Some(Bracket {
                stop: 7.5,
                target: Some(33.)
            })
        })
    ));
    r.advance(&bar(6, [15., 16., 14., 15.]), true).unwrap();
    assert_eq!(r.report().fills[0].index, 6);
}
#[test]
fn order_block_retest_or_invalidation() {
    let mut spec = smc();
    spec.smc.entry_mode = EntryMode::OrderBlockRetest;
    for (row, signal) in [
        ([15., 15.5, 10.5, 12.], true),
        ([12., 12.5, 6.5, 7.], false),
    ] {
        let mut r = Runner::for_interval(spec, 60000).unwrap();
        for (i, v) in SETUP.into_iter().enumerate() {
            r.advance(&bar(i, v), true).unwrap();
            assert!(r.pending().is_none())
        }
        r.advance(&bar(6, row), true).unwrap();
        assert_eq!(r.pending().is_some(), signal);
        assert!(
            r.marks()
                .iter()
                .any(|m| m.kind == if signal { Kind::Retest } else { Kind::Breaker })
        );
    }
}
#[test]
fn higher_bias_waits_for_complete_bucket() {
    let mut spec = smc();
    spec.smc.higher_timeframe = Bias::M5;
    assert!(Runner::for_interval(spec, 300000).is_err());
    for gap in [false, true] {
        let mut r = Runner::for_interval(spec, 60000).unwrap();
        let mut hits = vec![];
        for i in 0..20 {
            if gap && i == 16 {
                continue;
            }
            let row = [
                [9., 10., 8., 9.],
                [9., 12., 9., 11.],
                [11., 11., 9., 10.],
                [10., 14., 10., 13.],
            ][i / 5];
            r.advance(&bar(i, row), true).unwrap();
            if r.marks().iter().any(|m| m.kind == Kind::HtfBias) {
                hits.push(i)
            }
        }
        assert_eq!(hits, if gap { vec![] } else { vec![19] });
    }
}
#[test]
fn validates_overrides() {
    for s in [
        r#"{"id":"adx-rsi","inputs":{"rsi_period":2.5}}"#,
        r#"{"id":"smc-structure","smc":{"swing_length":0}}"#,
        r#"{"id":"adx-rsi","inputs":{"volume_window":5}}"#,
        r#"{"id":"perpetual-regime-momentum"}"#,
    ] {
        assert!(Runner::new(serde_json::from_str(s).unwrap()).is_err());
    }
    assert!(serde_json::from_str::<Specification>(r#"{"inputs":{"wrong":1}}"#).is_err());
}
#[test]
fn every_strategy_restores_the_same_signals_and_trades() {
    assert_eq!(directory().len(), 28);
    for entry in catalogue() {
        let mut spec = Specification {
            id: entry.id,
            ..Default::default()
        };
        spec.model.product = Product::perpetual();
        let step = if matches!(
            entry.id,
            StrategyId::PaperFuturesTimeSeriesMomentum | StrategyId::PaperTimeSeriesMomentum
        ) {
            86400000
        } else {
            3600000
        };
        let mut a = Runner::for_interval(spec, step).unwrap();
        let mut b = Runner::for_interval(spec, step).unwrap();
        for i in 0..700 {
            let c = 100. + (i as f64 * 0.17).sin() * 8. + (i as f64 * 1.7).sin();
            let mut bar = bar(i, [c - 0.25, c + 0.7, c - 0.9, c]);
            bar.open_ms = i as i64 * step;
            bar.volume = 1. + (i % 5) as f64;
            assert_eq!(
                a.advance(&bar, true).unwrap(),
                b.advance(&bar, true).unwrap(),
                "{}",
                entry.name
            );
            assert_eq!(a.take_fills(), b.take_fills(), "{}", entry.name);
            assert_eq!(a.report().equity, b.report().equity);
            assert_eq!(
                serde_json::to_value(a.pending()).unwrap(),
                serde_json::to_value(b.pending()).unwrap()
            );
            if i % 67 == 0 {
                b = serde_json::from_slice(&serde_json::to_vec(&b).unwrap()).unwrap();
            }
        }
    }
}
