//! Single-writer SQLite projections. A transaction is the boundary of a Paper advance.
use qc_market_data::{Bar, BarSequence, History, Market};
use qc_research::{Fill, Product, Reason, Runner, Specification};
use rusqlite::{Connection, OptionalExtension, TransactionBehavior, params};
use serde::{Deserialize, Serialize};
use std::{
    path::{Path, PathBuf},
    time::Duration,
};

mod recovery;
fn version(spec: Specification) -> Result<&'static str> {
    qc_research::catalogue()
        .iter()
        .find(|d| d.id == spec.id)
        .map(|d| d.version)
        .ok_or(Error::Version)
}
const ENGINE: &str = "native-paper-v2";
fn apply_engine(engine: &str, runner: &mut Runner) -> Result<()> {
    match engine {
        ENGINE => Ok(()),
        "native-paper-v1" => {
            runner.use_legacy_paper_v1();
            Ok(())
        }
        _ => Err(Error::Version),
    }
}
#[derive(Debug, PartialEq)]
pub enum Error {
    NotFound,
    Stopped,
    Conflict,
    Gap,
    Invalid,
    Version,
    Storage,
}
impl From<rusqlite::Error> for Error {
    fn from(_: rusqlite::Error) -> Self {
        Self::Storage
    }
}
impl From<serde_json::Error> for Error {
    fn from(_: serde_json::Error) -> Self {
        Self::Storage
    }
}
type Result<T> = std::result::Result<T, Error>;
#[derive(Clone)]
pub struct Ledger(PathBuf);
#[derive(Serialize, Deserialize, Debug)]
pub struct Summary {
    pub market: Market,
    pub spec: Specification,
    #[serde(default)]
    pub strategy_version: String,
    pub bars: usize,
    pub fills: i64,
    #[serde(default)]
    pub orders: i64,
    pub last_ms: Option<i64>,
    pub activation_ms: Option<i64>,
    pub equity: f64,
    pub cash: f64,
    pub quantity: f64,
    pub fees: f64,
    pub drawdown: f64,
}
#[derive(Serialize, Debug)]
pub struct Run {
    pub id: i64,
    pub running: bool,
    pub auto: bool,
    pub error: Option<String>,
    pub summary: Summary,
}
#[derive(Serialize, Debug)]
pub struct Execution {
    pub seq: i64,
    pub time: i64,
    pub fill: Fill,
}

impl Ledger {
    pub fn open(path: &Path) -> Result<Self> {
        let ledger = Self(path.into());
        let db = ledger.connect()?;
        db.execute_batch(include_str!("schema.sql"))?;
        Ok(ledger)
    }
    fn connect(&self) -> Result<Connection> {
        let db = Connection::open(&self.0)?;
        db.busy_timeout(Duration::from_secs(5))?;
        db.execute_batch("PRAGMA foreign_keys=ON;")?;
        Ok(db)
    }
    /// A missing identity store must never be bootstrapped over existing owners.
    pub fn has_runs(&self) -> Result<bool> {
        Ok(self
            .connect()?
            .query_row("SELECT EXISTS(SELECT 1 FROM runs)", [], |r| r.get(0))?)
    }
    pub fn create(&self, user: i64, m: Market, spec: Specification, auto: bool) -> Result<i64> {
        if spec.model.product != Product::Spot
            || m.symbol.trim().is_empty()
            || m.source.trim().is_empty()
        {
            return Err(Error::Invalid);
        }
        let spec = spec.normalized().map_err(|_| Error::Invalid)?;
        let runner = Runner::for_interval(spec, m.interval_ms().map_err(|_| Error::Invalid)?)
            .map_err(|_| Error::Invalid)?;
        let summary = Summary {
            strategy_version: version(spec)?.into(),
            market: m,
            spec,
            bars: 0,
            fills: 0,
            orders: 0,
            last_ms: None,
            activation_ms: None,
            equity: spec.settings.cash,
            cash: spec.settings.cash,
            quantity: 0.,
            fees: 0.,
            drawdown: 0.,
        };
        let db = self.connect()?;
        db.execute(
            "INSERT INTO runs(owner,engine,auto,summary,checkpoint) VALUES(?,?,?,?,?)",
            params![
                user,
                ENGINE,
                auto,
                serde_json::to_string(&summary)?,
                serde_json::to_vec(&runner)?
            ],
        )?;
        Ok(db.last_insert_rowid())
    }
    pub fn list(&self, user: i64) -> Result<Vec<Run>> {
        let db = self.connect()?;
        let mut stmt = db.prepare(
            "SELECT id,running,auto,error,summary FROM runs WHERE owner=? ORDER BY id DESC",
        )?;
        let mut rows = stmt.query([user])?;
        let mut out = Vec::new();
        while let Some(r) = rows.next()? {
            out.push(Run {
                id: r.get(0)?,
                running: r.get(1)?,
                auto: r.get(2)?,
                error: r.get(3)?,
                summary: serde_json::from_str(&r.get::<_, String>(4)?)?,
            });
        }
        Ok(out)
    }
    pub fn running(&self) -> Result<Vec<(i64, i64, Market)>> {
        let db = self.connect()?;
        let mut stmt = db.prepare("SELECT owner,id,summary FROM runs WHERE running AND auto")?;
        let mut rows = stmt.query([])?;
        let mut out = Vec::new();
        while let Some(r) = rows.next()? {
            out.push((
                r.get(0)?,
                r.get(1)?,
                serde_json::from_str::<Summary>(&r.get::<_, String>(2)?)?.market,
            ));
        }
        Ok(out)
    }
    pub fn set_running(&self, user: i64, id: i64, running: bool) -> Result<()> {
        if self.connect()?.execute(
            "UPDATE runs SET running=? WHERE id=? AND owner=?",
            params![running, id, user],
        )? != 1
        {
            return Err(Error::NotFound);
        }
        Ok(())
    }
    pub fn set_error(&self, user: i64, id: i64, error: &str) -> Result<()> {
        self.connect()?.execute(
            "UPDATE runs SET error=? WHERE id=? AND owner=? AND running AND error IS NOT ?1",
            params![error, id, user],
        )?;
        Ok(())
    }
    pub fn orders(&self, user: i64, id: i64, before: i64) -> Result<Vec<serde_json::Value>> {
        let db = self.connect()?;
        if !db.query_row(
            "SELECT EXISTS(SELECT 1 FROM runs WHERE owner=? AND id=?)",
            [user, id],
            |r| r.get::<_, bool>(0),
        )? {
            return Err(Error::NotFound);
        }
        let mut stmt=db.prepare("SELECT seq,signal_ms,intent,status,fill_seq FROM orders WHERE run_id=? AND seq<? ORDER BY seq DESC LIMIT 100")?;
        let mut rows = stmt.query([id, before])?;
        let mut output = Vec::new();
        while let Some(r) = rows.next()? {
            let intent: serde_json::Value = serde_json::from_slice(&r.get::<_, Vec<u8>>(2)?)?;
            output.push(serde_json::json!({
                "seq":r.get::<_,i64>(0)?, "signal_ms":r.get::<_,i64>(1)?,
                "intent":intent, "status":r.get::<_,String>(3)?, "fill_seq":r.get::<_,Option<i64>>(4)?
            }));
        }
        Ok(output)
    }
    pub fn fills(&self, user: i64, id: i64, before: i64) -> Result<Vec<Execution>> {
        let db = self.connect()?;
        if !db.query_row(
            "SELECT EXISTS(SELECT 1 FROM runs WHERE owner=? AND id=?)",
            [user, id],
            |row| row.get::<_, bool>(0),
        )? {
            return Err(Error::NotFound);
        }
        let mut stmt = db.prepare(
            "SELECT seq,time,fill FROM fills WHERE run_id=? AND seq<? ORDER BY seq DESC LIMIT 100",
        )?;
        let mut rows = stmt.query([id, before])?;
        let mut out = Vec::new();
        while let Some(r) = rows.next()? {
            out.push(Execution {
                seq: r.get(0)?,
                time: r.get(1)?,
                fill: serde_json::from_slice(&r.get::<_, Vec<u8>>(2)?)?,
            });
        }
        Ok(out)
    }
    pub fn advance(
        &self,
        user: i64,
        id: i64,
        market: &Market,
        bars: &[Bar],
        now: i64,
    ) -> Result<usize> {
        self.append(user, id, market, bars, now, false)
    }
    pub fn synchronize(&self, user: i64, id: i64, history: &History, now: i64) -> Result<usize> {
        self.append(user, id, history.market(), history.bars(), now, true)
    }
    fn append(
        &self,
        user: i64,
        id: i64,
        market: &Market,
        bars: &[Bar],
        now: i64,
        automatic: bool,
    ) -> Result<usize> {
        if bars.is_empty() || bars.len() > 10000 {
            return Err(Error::Invalid);
        }
        let mut sequence = BarSequence::new(market, now).map_err(|_| Error::Invalid)?;
        for bar in bars {
            if !sequence.check(bar).map_err(|_| Error::Invalid)? {
                return Err(Error::Invalid);
            }
        }
        let mut db = self.connect()?;
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let (engine, running, summary, checkpoint, auto): (String, bool, String, Vec<u8>, bool) =
            tx.query_row(
                "SELECT engine,running,summary,checkpoint,auto FROM runs WHERE owner=? AND id=?",
                [user, id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
            )
            .optional()?
            .ok_or(Error::NotFound)?;
        if !running {
            return Err(Error::Stopped);
        }
        if auto != automatic {
            return Err(Error::Conflict);
        }
        let mut state: Summary = serde_json::from_str(&summary)?;
        if state.strategy_version != version(state.spec)? {
            return Err(Error::Version);
        }
        if &state.market != market {
            return Err(Error::Conflict);
        }
        let mut runner: Runner = serde_json::from_slice(&checkpoint)?;
        apply_engine(&engine, &mut runner)?;
        if runner.count() != state.bars || runner.last() != state.last_ms {
            return Err(Error::Conflict);
        }
        let step = market.interval_ms().map_err(|_| Error::Invalid)?;
        let activation = *state
            .activation_ms
            .get_or_insert(bars.last().unwrap().open_ms);
        let mut accepted = 0;
        // A venue returns an overlapping tail. Recheck the boundary candle, not every
        // old row. Manual imports still check every duplicate for an exact match.
        let bars = if automatic && let Some(last) = state.last_ms {
            let start = bars.partition_point(|b| b.open_ms < last);
            if start == bars.len() {
                return Err(Error::Gap);
            }
            &bars[start..]
        } else {
            bars
        };
        {
            // Prepare once for a whole transaction, not once per candle. Keep the
            // SQL statement lifetimes shorter than the transaction they borrow.
            let mut existing = tx.prepare("SELECT candle FROM bars WHERE run_id=? AND time=?")?;
            let mut insert_bar =
                tx.prepare("INSERT INTO bars(run_id,time,candle,snapshot) VALUES(?,?,?,?)")?;
            let mut insert_fill =
                tx.prepare("INSERT INTO fills(run_id,seq,time,fill) VALUES(?,?,?,?)")?;
            let mut settle_order = tx.prepare(
                "UPDATE orders SET status=?, fill_seq=? WHERE run_id=? AND seq=? AND status='pending'",
            )?;
            let mut insert_order = tx.prepare(
                "INSERT INTO orders(run_id,seq,signal_ms,intent,status) VALUES(?,?,?,?,'pending')",
            )?;
            for bar in bars {
                let time = bar.open_ms;
                if let Some(last) = runner.last() {
                    if time <= last {
                        let old = existing
                            .query_row([id, time], |r| r.get::<_, Vec<u8>>(0))
                            .optional()?
                            .ok_or(Error::Conflict)?;
                        if serde_json::from_slice::<Bar>(&old)? != *bar {
                            return Err(Error::Conflict);
                        }
                        continue;
                    }
                    if last.checked_add(step) != Some(time) {
                        return Err(Error::Gap);
                    }
                }
                let had_pending = runner.pending().is_some();
                runner
                    .advance(bar, time >= activation)
                    .map_err(|_| Error::Invalid)?;
                insert_bar.execute(params![
                    id,
                    time,
                    serde_json::to_vec(bar)?,
                    serde_json::to_vec(runner.report())?
                ])?;
                let mut matched = None;
                for fill in runner.take_fills() {
                    state.fills = state.fills.checked_add(1).ok_or(Error::Conflict)?;
                    if matches!(
                        fill.reason,
                        Reason::Entry | Reason::Exit | Reason::Rebalance
                    ) {
                        matched = Some(state.fills);
                    }
                    insert_fill.execute(params![
                        id,
                        state.fills,
                        time,
                        serde_json::to_vec(&fill)?
                    ])?;
                }
                if had_pending {
                    let status = if matched.is_some() {
                        "filled"
                    } else {
                        "cancelled"
                    };
                    if settle_order.execute(params![status, matched, id, state.orders])? != 1 {
                        return Err(Error::Conflict);
                    }
                }
                if let Some(intent) = runner.pending() {
                    state.orders = state.orders.checked_add(1).ok_or(Error::Conflict)?;
                    insert_order.execute(params![
                        id,
                        state.orders,
                        time,
                        serde_json::to_vec(&intent)?
                    ])?;
                }
                accepted += 1;
            }
        }
        if accepted == 0 {
            tx.execute(
                "UPDATE runs SET error=NULL WHERE id=? AND owner=? AND error IS NOT NULL",
                [id, user],
            )?;
            tx.commit()?;
            return Ok(0);
        }
        let report = runner.report();
        state.bars = runner.count();
        state.last_ms = runner.last();
        state.equity = report.equity;
        state.cash = report.cash;
        state.quantity = report.quantity;
        state.fees = report.fees;
        state.drawdown = report.max_drawdown;
        tx.execute(
            "UPDATE runs SET summary=?,checkpoint=?,error=NULL WHERE id=? AND owner=?",
            params![
                serde_json::to_string(&state)?,
                serde_json::to_vec(&runner)?,
                id,
                user
            ],
        )?;
        tx.commit()?;
        Ok(accepted)
    }
}
