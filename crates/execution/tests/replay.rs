use qc_execution::{Bracket, Config, Intent, Product, Reason, Side, Size, simulate};
use qc_market_data::{Bar, History, Market};

fn history(prices: &[(f64, f64, f64)]) -> History {
    let bars = prices
        .iter()
        .enumerate()
        .map(|(i, &(open, high, low))| Bar {
            open_ms: i as i64 * 3_600_000,
            open,
            high,
            low,
            close: open,
            volume: 1.,
        })
        .collect();
    History::completed(
        Market {
            source: "fixture".into(),
            symbol: "TEST/USD".into(),
            timeframe: "1h".into(),
        },
        bars,
        i64::MAX,
    )
    .unwrap()
}
fn config(product: Product) -> Config {
    Config {
        initial_cash: 10_000.,
        product,
        fee: 0.,
        slippage: 0.,
    }
}
fn contract() -> Product {
    Product::Perpetual {
        leverage: 5.,
        margin: 0.5,
        maintenance: 0.005,
        funding_8h: 0.,
    }
}
fn entry(stop: f64, target: f64) -> Intent {
    Intent::Enter {
        side: Side::Buy,
        size: Size::Units(10.),
        bracket: Some(Bracket {
            stop,
            target: Some(target),
        }),
    }
}

#[test]
fn planned_exit_executes_before_intrabar_extremes_not_before_gaps() {
    for (open, low, reason, price) in [
        (102., 94., Reason::Exit, 102.),
        (90., 80., Reason::StopGap, 90.),
    ] {
        let h = history(&[(100., 101., 99.), (100., 103., 98.), (open, 112., low)]);
        let r = simulate(&h, config(Product::Spot), |i, _, _| match i {
            0 => Some(entry(95., 110.)),
            1 => Some(Intent::Exit),
            _ => None,
        })
        .unwrap();
        assert_eq!(r.fills.len(), 2);
        assert_eq!((r.fills[1].reason, r.fills[1].price), (reason, price));
        assert_eq!(r.quantity, 0.);
    }
}

#[test]
fn leveraged_targets_are_symmetric_and_can_always_flatten() {
    for fraction in [2., -2., 10., -10.] {
        let h = history(&[(100., 100., 100.); 3]);
        let r = simulate(&h, config(contract()), |i, _, _| {
            Some(Intent::Target(if i == 0 { fraction } else { 0. }))
        })
        .unwrap();
        let quantity = fraction.abs().min(2.5) * 100.;
        assert_eq!(r.fills.len(), 2);
        assert_eq!(r.fills[0].quantity, quantity);
        assert_eq!(r.fills[1].quantity, quantity);
        assert_ne!(r.fills[0].side, r.fills[1].side);
        assert_eq!((r.quantity, r.equity), (0., 10_000.));
    }
}

#[test]
fn spot_rejects_shorts_and_revalues_at_open() {
    let h = history(&[(100., 100., 100.), (100., 100., 100.), (200., 200., 200.)]);
    assert!(
        simulate(&h, config(Product::Spot), |_, _, _| Some(Intent::Target(
            -0.2
        )))
        .is_err()
    );
    let r = simulate(&h, config(Product::Spot), |_, _, _| {
        Some(Intent::Target(0.5))
    })
    .unwrap();
    assert_eq!(
        (r.fills[0].quantity, r.fills[1].quantity, r.quantity),
        (50., 12.5, 37.5)
    );
}

#[test]
fn conservative_stop_and_nearest_adverse_boundary() {
    for (stop, expected) in [(95., Reason::Stop), (75., Reason::Liquidation)] {
        let h = history(&[(100., 100., 100.), (100., 115., 70.)]);
        let r = simulate(&h, config(contract()), |_, _, _| Some(entry(stop, 110.))).unwrap();
        assert_eq!(r.fills[1].reason, expected);
        assert_eq!(r.liquidations, usize::from(expected == Reason::Liquidation));
    }
}

#[test]
fn funding_applies_to_carried_position_before_open_exit() {
    let h = history(&[(100., 100., 100.); 9]);
    let mut mode = contract();
    if let Product::Perpetual {
        ref mut funding_8h, ..
    } = mode
    {
        *funding_8h = 0.0001;
    }
    for fraction in [1., -1.] {
        let r = simulate(&h, config(mode), |i, _, _| match i {
            0 => Some(Intent::Target(fraction)),
            7 => Some(Intent::Exit),
            _ => None,
        })
        .unwrap();
        assert_eq!(r.funding, fraction);
        assert_eq!(r.equity, 10_000. - fraction);
    }
}

#[test]
fn risk_budget_includes_costs_and_requires_a_protective_stop() {
    let h = history(&[(100., 100., 100.); 2]);
    let cfg = Config {
        fee: 0.001,
        ..config(Product::Spot)
    };
    let entry = |stop: Option<f64>| {
        Some(Intent::Enter {
            side: Side::Buy,
            size: Size::Risk(0.01),
            bracket: stop.map(|stop| Bracket { stop, target: None }),
        })
    };
    let r = simulate(&h, cfg, |_, _, _| entry(Some(98.))).unwrap();
    assert!((r.quantity - 45.495905).abs() < 1e-6);
    assert!(r.quantity * (2. + 0.198) <= 100.);
    assert!(simulate(&h, cfg, |_, _, _| entry(None)).is_err());
    assert!(
        simulate(&h, cfg, |_, _, _| entry(Some(101.)))
            .unwrap()
            .fills
            .is_empty()
    );
}

#[test]
fn invalid_parameters_and_zero_margin_cannot_open_orders() {
    let h = history(&[(100., 100., 100.); 2]);
    let mut cfg = config(contract());
    if let Product::Perpetual { ref mut margin, .. } = cfg.product {
        *margin = 0.;
    }
    assert!(
        simulate(&h, cfg, |_, _, _| Some(entry(95., 110.)))
            .unwrap()
            .fills
            .is_empty()
    );
    cfg.fee = f64::NAN;
    assert!(simulate(&h, cfg, |_, _, _| None).is_err());
    let mut cfg = config(contract());
    if let Product::Perpetual {
        ref mut maintenance,
        ..
    } = cfg.product
    {
        *maintenance = 0.2;
    }
    assert!(simulate(&h, cfg, |_, _, _| None).is_err());
}

#[test]
fn utc_funding_crosses_multiple_boundaries_when_bars_are_missing() {
    let h = history(&[(100., 100., 100.); 3]);
    let mut bars = h.bars().to_vec();
    for (b, hour) in bars.iter_mut().zip([6, 7, 16]) {
        b.open_ms = hour * 3_600_000;
    }
    let gap = History::completed(h.market().clone(), bars, i64::MAX).unwrap();
    let mut mode = contract();
    if let Product::Perpetual {
        ref mut funding_8h, ..
    } = mode
    {
        *funding_8h = 0.0001;
    }
    let r = simulate(&gap, config(mode), |i, _, _| {
        (i == 0).then_some(Intent::Target(1.))
    })
    .unwrap();
    assert_eq!(r.funding, 2.);
}

#[test]
fn short_profit_gap_closes_once_and_removes_the_sibling_stop() {
    let h = history(&[(100., 100., 100.), (100., 102., 99.), (90., 110., 89.)]);
    let r = simulate(&h, config(contract()), |i, _, _| {
        (i == 0).then_some(Intent::Enter {
            side: Side::Sell,
            size: Size::Units(5.),
            bracket: Some(Bracket {
                stop: 105.,
                target: Some(95.),
            }),
        })
    })
    .unwrap();
    assert_eq!(r.fills.len(), 2);
    assert_eq!(
        (r.fills[1].reason, r.fills[1].price),
        (Reason::ProfitGap, 90.)
    );
    assert_eq!((r.quantity, r.equity), (0., 10_050.));
}

#[test]
fn slippage_can_leave_a_new_stop_beyond_the_raw_open() {
    let h = history(&[(100., 100., 100.), (100., 102., 98.)]);
    for (side, stop, exit) in [(Side::Buy, 100.25, 99.5), (Side::Sell, 99.75, 100.5)] {
        let cfg = Config {
            slippage: 0.005,
            ..config(contract())
        };
        let r = simulate(&h, cfg, |_, _, _| {
            Some(Intent::Enter {
                side,
                size: Size::Units(1.),
                bracket: Some(Bracket { stop, target: None }),
            })
        })
        .unwrap();
        assert_eq!(r.fills.len(), 2);
        assert_eq!(r.fills[1].reason, Reason::StopGap);
        assert!((r.fills[1].price - exit).abs() < 1e-10);
        assert_eq!(r.quantity, 0.);
    }
}
