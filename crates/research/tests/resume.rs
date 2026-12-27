use qc_market_data::Bar;
use qc_research::{Runner, Specification, catalogue};

#[test]
fn checkpoint_keeps_pending_intent_and_indicator_state() {
    for entry in catalogue() {
        if !entry.id.classic() {
            continue;
        } // Other strategies require distinct periods and products; see systems.rs.
        let spec = Specification {
            id: entry.id,
            ..Default::default()
        };
        let mut uninterrupted = Runner::new(spec).unwrap();
        let mut resumed = Runner::new(spec).unwrap();
        for i in 0..220 {
            let p = 100. + (i as f64 * 0.17).sin() * 9.;
            let b = Bar {
                open_ms: i * 86_400_000,
                open: p,
                high: p + 0.1,
                low: p - 0.1,
                close: p,
                volume: 1.,
            };
            let lines = uninterrupted.advance(&b, true).unwrap();
            assert_eq!(resumed.advance(&b, true).unwrap(), lines);
            let fills = resumed.take_fills();
            assert_eq!(fills, uninterrupted.take_fills());
            assert_eq!(resumed.report().equity, uninterrupted.report().equity);
            resumed = serde_json::from_slice(&serde_json::to_vec(&resumed).unwrap()).unwrap();
        }
        assert_eq!(resumed.count(), 220);
        assert!(resumed.report().fees > 0.);
    }
}
