PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, engine TEXT NOT NULL,
    running INTEGER NOT NULL DEFAULT 0, auto INTEGER NOT NULL, error TEXT,
    summary TEXT NOT NULL, checkpoint BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS by_owner ON runs(owner,id);
-- Keep the scheduler's scan proportional to active automated runs, not the journal age.
CREATE INDEX IF NOT EXISTS active_auto_runs ON runs(owner,id) WHERE running AND auto;
CREATE TABLE IF NOT EXISTS bars (
    run_id INTEGER NOT NULL REFERENCES runs(id), time INTEGER NOT NULL,
    candle BLOB NOT NULL, snapshot BLOB NOT NULL, PRIMARY KEY(run_id,time)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS fills (
    run_id INTEGER NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
    time INTEGER NOT NULL, fill BLOB NOT NULL, PRIMARY KEY(run_id,seq),
    FOREIGN KEY(run_id,time) REFERENCES bars(run_id,time)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS orders (
    run_id INTEGER NOT NULL REFERENCES runs(id), seq INTEGER NOT NULL,
    signal_ms INTEGER NOT NULL, intent BLOB NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','filled','cancelled')),
    fill_seq INTEGER, PRIMARY KEY(run_id,seq), UNIQUE(run_id,signal_ms),
    FOREIGN KEY(run_id,signal_ms) REFERENCES bars(run_id,time),
    FOREIGN KEY(run_id,fill_seq) REFERENCES fills(run_id,seq)
) WITHOUT ROWID;
