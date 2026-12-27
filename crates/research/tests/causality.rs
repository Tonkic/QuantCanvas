use qc_market_data::{Bar, History, Market};
use qc_research::{Average, Model, Product, Reason, Settings, Sizing, run};

fn series(count: usize) -> History {
    let bars = (0..count)
        .map(|i| {
            let close = 100. + (i as f64 * 0.18).sin() * 8.;
            Bar {
                open_ms: i as i64 * 60_000,
                open: close,
                high: close + 1.,
                low: close - 1.,
                close,
                volume: 1.,
            }
        })
        .collect();
    History::completed(
        Market {
            source: "fixture".into(),
            symbol: "A/B".into(),
            timeframe: "1m".into(),
        },
        bars,
        i64::MAX,
    )
    .unwrap()
}

#[test]
fn future_prices_never_change_a_completed_prefix() {
    for average in [Average::Simple, Average::Exponential] {
        for sizing in [Sizing::Fixed, Sizing::Exposure(0.5), Sizing::AtrRisk(0.01)] {
            let model = Model {
                product: Product::perpetual(),
                average,
                sizing,
            };
            let s = Settings {
                fast: 4,
                slow: 10,
                ..Settings::default()
            };
            let short = run(&series(170), s, model).unwrap();
            let full = run(&series(400), s, model).unwrap();
            assert_eq!(&short.fast[3..], &full.fast[3..170]);
            assert_eq!(&short.slow[9..], &full.slow[9..170]);
            assert!(!short.fills.is_empty());
            let n = full.fills.partition_point(|f| f.index < 170);
            assert_eq!(short.fills.len(), n);
            for (a, b) in short.fills.iter().zip(&full.fills[..n]) {
                assert_eq!(
                    (a.index, a.price, a.quantity, a.side, a.reason),
                    (b.index, b.price, b.quantity, b.side, b.reason)
                );
            }
            if matches!(sizing, Sizing::AtrRisk(_)) {
                assert!(short.fills.iter().all(|fill| fill.index >= 15));
                assert!(
                    short
                        .fills
                        .iter()
                        .any(|fill| matches!(fill.reason, Reason::Profit | Reason::Stop))
                );
            }
        }
    }
}
