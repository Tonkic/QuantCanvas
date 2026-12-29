use qc_indicators::studies::{calculate, catalogue, profile};
use qc_market_data::Bar;
fn bars() -> Vec<Bar> {
    (0..320)
        .map(|i| {
            let x = 100. + (i as f64 * 0.2).sin() * 5.;
            Bar {
                open_ms: i * 3600000,
                open: x,
                high: x + 2.,
                low: x - 2.,
                close: x + (i as f64).cos(),
                volume: (i % 17) as f64,
            }
        })
        .collect()
}
#[test]
fn every_study_computes_aligned_values_and_handles_flat_bars() {
    let b = bars();
    let flat = vec![
        Bar {
            open_ms: 0,
            open: 10.,
            close: 10.,
            low: 10.,
            high: 10.,
            volume: 0.
        };
        180
    ];
    let mut ids = std::collections::HashSet::new();
    for d in catalogue() {
        assert!(ids.insert(&d.id));
        let lines = calculate(&d.id, &b).unwrap();
        assert!(
            lines.iter().any(|l| l.values.iter().any(|v| v.is_finite())),
            "{}",
            d.id
        );
        for input in [&b[..], &b[..1], &b[..0], &flat[..]] {
            for line in calculate(&d.id, input).unwrap() {
                assert_eq!(line.values.len(), input.len());
                assert!(!line.values.iter().any(|v| v.is_infinite()), "{}", d.id)
            }
        }
        if !matches!(d.id.as_str(), "ZIGZAG" | "ICHIMOKU" | "VPVR" | "PIVOT") {
            let prefix = calculate(&d.id, &b[..157]).unwrap();
            for (a, z) in prefix.iter().zip(lines) {
                for (&x, &y) in a.values.iter().zip(&z.values) {
                    assert!(x == y || x.is_nan() && y.is_nan(), "{}", d.id)
                }
            }
        }
    }
    assert_eq!(ids.len(), 97);
    assert_eq!(catalogue().iter().filter(|d| d.overlay).count(), 30);
    assert!(calculate("missing", &b).is_err());
}
#[test]
fn warmup_and_prior_channel_are_explicit() {
    let b = bars();
    let ma = calculate("MA", &b).unwrap();
    assert!(ma[0].values[3].is_nan());
    assert_eq!(
        ma[0].values[4],
        b[..5].iter().map(|a| a.close).sum::<f64>() / 5.
    );
    let prev = calculate("PRICE_CH", &b).unwrap();
    assert!(prev[0].values[19].is_nan());
    assert_eq!(
        prev[0].values[20],
        calculate("DC", &b).unwrap()[0].values[19]
    );
    let r = calculate("RSI", &b).unwrap();
    assert!(r[0].values[5].is_nan());
    assert!(r[0].values[6].is_finite());
}
#[test]
fn volume_is_conserved_and_vwap_restarts_at_utc_day() {
    let b = bars();
    let p = profile(&b[7..210]);
    assert_eq!(p.bins.len(), 28);
    assert!(
        (p.bins.iter().map(|x| x.total()).sum::<f64>()
            - b[7..210].iter().map(|x| x.volume).sum::<f64>())
        .abs()
            < 1e-7
    );
    assert!(p.val <= p.poc && p.poc <= p.vah);
    let v = calculate("VWAP", &b).unwrap();
    for i in [0, 1, 24, 48] {
        let a = b[i];
        assert!((v[0].values[i] - (a.high + a.low + a.close) / 3.).abs() < 1e-10)
    }
    assert!(profile(&b[..1]).bins.is_empty());
}
