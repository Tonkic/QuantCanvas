use qc_market_data::{Bar, Market};
use qc_paper::{Error, Ledger};
use qc_research::{Settings, Specification};
fn market() -> Market {
    Market {
        source: "fixture".into(),
        symbol: "A/B".into(),
        timeframe: "1m".into(),
    }
}
fn bar(i: i64, price: f64) -> Bar {
    Bar {
        open_ms: i * 60000,
        open: price,
        high: price,
        low: price,
        close: price,
        volume: 1.,
    }
}
fn spec() -> Specification {
    Specification {
        settings: Settings {
            fast: 2,
            slow: 3,
            ..Default::default()
        },
        ..Default::default()
    }
}
#[test]
fn restart_does_not_replay_the_journal_and_duplicates_are_idempotent() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("test.db");
    let db = Ledger::open(&path).unwrap();
    let m = market();
    let id = db.create(1, m.clone(), spec(), false).unwrap();
    let input = [bar(0, 4.), bar(1, 3.), bar(2, 2.), bar(3, 5.)];
    assert_eq!(db.advance(1, id, &m, &input, 240000), Err(Error::Stopped));
    db.set_running(1, id, true).unwrap();
    assert_eq!(db.advance(1, id, &m, &input, 240000), Ok(4));
    assert_eq!(db.advance(1, id, &m, &input, 240000), Ok(0));
    assert_eq!(db.advance(2, id, &m, &input, 240000), Err(Error::NotFound));
    assert!(db.list(2).unwrap().is_empty());
    assert_eq!(
        db.advance(1, id, &m, &[bar(3, 6.)], 240000),
        Err(Error::Conflict)
    );
    assert_eq!(
        db.advance(1, id, &m, &[bar(4, 6.)], 290000),
        Err(Error::Invalid)
    );
    assert_eq!(
        db.advance(1, id, &m, &[bar(4, 6.), bar(6, 7.)], 500000),
        Err(Error::Gap)
    );
    assert!(db.fills(1, id, i64::MAX).unwrap().is_empty());
    let pending = db.orders(1, id, i64::MAX).unwrap();
    assert_eq!(pending.len(), 1);
    assert_eq!(pending[0]["status"], "pending");
    drop(db);
    let db = Ledger::open(&path).unwrap();
    assert_eq!(db.list(1).unwrap()[0].summary.bars, 4);
    let threads: Vec<_> = (0..2)
        .map(|_| {
            let db = db.clone();
            std::thread::spawn(move || db.advance(1, id, &market(), &[bar(4, 6.)], 300000).unwrap())
        })
        .collect();
    assert_eq!(
        threads
            .into_iter()
            .map(|t| t.join().unwrap())
            .sum::<usize>(),
        1
    );
    let fills = db.fills(1, id, i64::MAX).unwrap();
    assert_eq!(fills.len(), 1);
    assert_eq!(fills[0].time, 240000);
    let completed = db.orders(1, id, i64::MAX).unwrap();
    assert_eq!(completed[0]["status"], "filled");
    assert_eq!(completed[0]["fill_seq"], 1);
    assert_eq!(completed[0]["signal_ms"], 180000);
    assert!(db.fills(1, id, 1).unwrap().is_empty());
    assert_eq!(db.list(1).unwrap()[0].summary.activation_ms, Some(180000));
}
#[test]
fn warmup_suppresses_historical_signals() {
    let dir = tempfile::tempdir().unwrap();
    let db = Ledger::open(&dir.path().join("test.db")).unwrap();
    let m = market();
    let id = db.create(7, m.clone(), spec(), true).unwrap();
    db.set_running(7, id, true).unwrap();
    let input = [
        bar(0, 4.),
        bar(1, 3.),
        bar(2, 2.),
        bar(3, 5.),
        bar(4, 6.),
        bar(5, 7.),
    ];
    assert_eq!(db.advance(7, id, &m, &input, 360000), Err(Error::Conflict));
    let history = qc_market_data::History::completed(m, input.to_vec(), 360000).unwrap();
    assert_eq!(db.synchronize(7, id, &history, 360000), Ok(6));
    assert_eq!(db.synchronize(7, id, &history, 360000), Ok(0));
    assert_eq!(db.list(7).unwrap()[0].summary.fills, 0);
    assert_eq!(db.running().unwrap().len(), 1);
    db.set_running(7, id, false).unwrap();
    assert!(db.running().unwrap().is_empty());
}

#[test]
fn rebuild_repairs_checkpoint_but_rejects_a_changed_journal() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("repair.db");
    let db = Ledger::open(&path).unwrap();
    let m = market();
    let id = db.create(1, m.clone(), spec(), false).unwrap();
    db.set_running(1, id, true).unwrap();
    db.advance(
        1,
        id,
        &m,
        &[bar(0, 4.), bar(1, 3.), bar(2, 2.), bar(3, 5.)],
        240000,
    )
    .unwrap();
    assert_eq!(db.rebuild(1, id), Err(Error::Conflict));
    db.set_running(1, id, false).unwrap();
    let raw = rusqlite::Connection::open(&path).unwrap();
    raw.execute("UPDATE runs SET checkpoint=x'00'", []).unwrap();
    assert_eq!(db.rebuild(2, id), Err(Error::NotFound));
    assert_eq!(db.rebuild(1, id), Ok(4));
    db.set_running(1, id, true).unwrap();
    db.advance(1, id, &m, &[bar(4, 6.)], 300000).unwrap();
    db.set_running(1, id, false).unwrap();
    assert_eq!(db.rebuild(1, id), Ok(5));
    // Simulate a damaged journal, leaving the order's expected fill number intact.
    raw.execute_batch(
        "PRAGMA foreign_keys=OFF; UPDATE fills SET seq=3; UPDATE runs SET checkpoint=x'00';",
    )
    .unwrap();
    assert_eq!(db.rebuild(1, id), Err(Error::Conflict));
    let checkpoint: Vec<u8> = raw
        .query_row("SELECT checkpoint FROM runs", [], |r| r.get(0))
        .unwrap();
    assert_eq!(checkpoint, [0]);
    raw.execute_batch("UPDATE fills SET seq=1; PRAGMA foreign_keys=ON;")
        .unwrap();
    assert_eq!(db.rebuild(1, id), Ok(5));
    raw.execute("UPDATE orders SET status='cancelled'", [])
        .unwrap();
    assert_eq!(db.rebuild(1, id), Err(Error::Conflict));
    assert_eq!(
        db.orders(1, id, i64::MAX).unwrap()[0]["status"],
        "cancelled"
    );
}

#[test]
fn repeated_errors_do_not_rewrite_the_run_and_success_clears_them() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("errors.db");
    let db = Ledger::open(&path).unwrap();
    let m = market();
    let id = db.create(1, m.clone(), spec(), false).unwrap();
    db.set_running(1, id, true).unwrap();
    let input = [bar(0, 4.)];
    assert_eq!(db.advance(1, id, &m, &input, 60000), Ok(1));
    let raw = rusqlite::Connection::open(&path).unwrap();
    raw.execute_batch(
        "CREATE TABLE changes_log(error TEXT);
        CREATE TRIGGER log_error AFTER UPDATE OF error ON runs BEGIN
            INSERT INTO changes_log VALUES(NEW.error); END;",
    )
    .unwrap();
    for message in ["Gap", "Gap", "Upstream", "Upstream"] {
        db.set_error(1, id, message).unwrap();
    }
    assert_eq!(db.list(1).unwrap()[0].error.as_deref(), Some("Upstream"));
    for _ in 0..2 {
        assert_eq!(db.advance(1, id, &m, &input, 60000), Ok(0));
    }
    assert_eq!(db.list(1).unwrap()[0].error, None);
    let writes: i64 = raw
        .query_row("SELECT count(*) FROM changes_log", [], |r| r.get(0))
        .unwrap();
    assert_eq!(writes, 3);
}

#[test]
fn old_checkpoint_and_new_run_keep_their_entry_gap_rules_during_rebuild() {
    use qc_research::{Reason, Sizing};
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("versions.db");
    let m = market();
    let mut s = spec();
    s.model.sizing = Sizing::AtrRisk(0.01);
    let mut candles: Vec<_> = (0..16).map(|i| bar(i, 116. - i as f64)).collect();
    candles.push(bar(16, 105.));
    for (legacy, reason) in [(true, Reason::Stop), (false, Reason::StopGap)] {
        let db = Ledger::open(&path).unwrap();
        let id = db.create(1, m.clone(), s, false).unwrap();
        db.set_running(1, id, true).unwrap();
        db.advance(1, id, &m, &candles, i64::MAX).unwrap();
        assert_eq!(db.orders(1, id, i64::MAX).unwrap()[0]["status"], "pending");
        let raw = rusqlite::Connection::open(&path).unwrap();
        let engine: String = raw
            .query_row("SELECT engine FROM runs WHERE id=?", [id], |r| r.get(0))
            .unwrap();
        assert_eq!(engine, "native-paper-v2");
        if legacy {
            raw.execute("UPDATE runs SET engine='native-paper-v1',summary=json_remove(summary,'$.spec.smc','$.spec.inputs'),checkpoint=CAST(json_remove(CAST(checkpoint AS TEXT),'$.strategy.Cross.spec.smc','$.strategy.Cross.spec.inputs') AS BLOB) WHERE id=?",[id]).unwrap();
        }
        drop(raw);
        drop(db);
        let db = Ledger::open(&path).unwrap();
        // The new stop is 102.5714..., between the raw open and slipped entry.
        db.advance(1, id, &m, &[bar(17, 102.55)], i64::MAX).unwrap();
        let fills = db.fills(1, id, i64::MAX).unwrap();
        assert_eq!(fills.len(), 2);
        assert_eq!(fills[0].fill.reason, reason);
        assert_eq!(db.orders(1, id, i64::MAX).unwrap()[0]["fill_seq"], 1);
        db.set_running(1, id, false).unwrap();
        assert_eq!(db.rebuild(1, id), Ok(18));
        assert_eq!(db.fills(1, id, i64::MAX).unwrap()[0].fill, fills[0].fill);
    }
}

#[test]
fn trailing_amendment_survives_restart_without_phantom_orders() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("trailing.db");
    let m = market();
    let s = Specification {
        id: qc_research::StrategyId::SmaAtrTrailing,
        ..Default::default()
    };
    let mut bars: Vec<_> = (0..101).map(|i| bar(i, 100.)).collect();
    bars.push(bar(101, 104.));
    for (open, fill_count) in [(104.5, 1), (105.5, 2)] {
        let db = Ledger::open(&path).unwrap();
        let id = db.create(1, m.clone(), s, false).unwrap();
        db.set_running(1, id, true).unwrap();
        db.advance(1, id, &m, &bars, i64::MAX).unwrap();
        db.advance(1, id, &m, &[bar(102, 105.)], i64::MAX).unwrap();
        let orders = db.orders(1, id, i64::MAX).unwrap();
        assert_eq!(orders.len(), 1);
        assert_eq!(orders[0]["status"], "filled");
        db.set_running(1, id, false).unwrap();
        assert_eq!(db.rebuild(1, id), Ok(103));
        drop(db);
        let db = Ledger::open(&path).unwrap();
        db.set_running(1, id, true).unwrap();
        // The pending stop is near 104.90. Reject an already crossed amendment;
        // otherwise it replaces the original stop before this candle's low.
        db.advance(
            1,
            id,
            &m,
            &[Bar {
                low: 104.4,
                ..bar(103, open)
            }],
            i64::MAX,
        )
        .unwrap();
        let fills = db.fills(1, id, i64::MAX).unwrap();
        assert_eq!(fills.len(), fill_count);
        if fill_count == 2 {
            assert_eq!(fills[0].fill.reason, qc_research::Reason::Stop);
            assert!(fills[0].fill.price > 104.8);
        }
        assert_eq!(db.orders(1, id, i64::MAX).unwrap(), orders);
        db.set_running(1, id, false).unwrap();
        assert_eq!(db.rebuild(1, id), Ok(104));
    }
}
