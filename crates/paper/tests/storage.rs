use qc_market_data::Market;
use qc_paper::Ledger;
use rusqlite::Connection;

#[test]
fn existing_database_gets_the_active_index_without_changing_rows() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("native-paper.db");
    let market = Market {
        source: "fixture".into(),
        symbol: "BTC/USD".into(),
        timeframe: "1m".into(),
    };
    let db = Ledger::open(&path).unwrap();
    let id = db
        .create(1, market.clone(), Default::default(), true)
        .unwrap();
    db.set_running(1, id, true).unwrap();
    let manual = db
        .create(1, market.clone(), Default::default(), false)
        .unwrap();
    db.set_running(1, manual, true).unwrap();
    db.create(2, market.clone(), Default::default(), true)
        .unwrap();
    drop(db);
    let snapshot = || {
        Connection::open(&path)
            .unwrap()
            .query_row(
                "SELECT summary,checkpoint FROM runs WHERE id=?",
                [id],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, Vec<u8>>(1)?)),
            )
            .unwrap()
    };
    // Reproduce the old on-disk schema: no active-run index.
    Connection::open(&path)
        .unwrap()
        .execute_batch("DROP INDEX active_auto_runs")
        .unwrap();
    let original = snapshot();
    for _ in 0..2 {
        let db = Ledger::open(&path).unwrap();
        assert_eq!(db.running().unwrap(), vec![(1, id, market.clone())]);
        assert_eq!(snapshot(), original);
    }
    let conn = Connection::open(&path).unwrap();
    let plan = conn
        .query_row(
            "EXPLAIN QUERY PLAN SELECT owner,id,summary FROM runs WHERE running AND auto",
            [],
            |r| r.get::<_, String>(3),
        )
        .unwrap();
    assert!(plan.contains("active_auto_runs"), "{plan}");
    assert_eq!(
        conn.query_row("PRAGMA quick_check", [], |r| r.get::<_, String>(0))
            .unwrap(),
        "ok"
    );
    assert!(
        !conn
            .prepare("PRAGMA foreign_key_check")
            .unwrap()
            .exists([])
            .unwrap()
    );
    assert!(
        rusqlite::version_number() >= 3_051_003,
        "SQLite {}",
        rusqlite::version()
    );
}
