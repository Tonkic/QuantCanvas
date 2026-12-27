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
