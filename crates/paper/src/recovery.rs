//! Rebuild derived execution state only. The journal is never rewritten.
use super::*;

impl Ledger {
    pub fn rebuild(&self, user: i64, id: i64) -> Result<usize> {
        let mut db = self.connect()?;
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let (engine, running, json): (String, bool, String) = tx
            .query_row(
                "SELECT engine,running,summary FROM runs WHERE owner=? AND id=?",
                [user, id],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .optional()?
            .ok_or(Error::NotFound)?;
        if running {
            return Err(Error::Conflict);
        }
        let state: Summary = serde_json::from_str(&json)?;
        if version(state.spec)? != state.strategy_version {
            return Err(Error::Version);
        }
        let step = state.market.interval_ms().map_err(|_| Error::Invalid)?;
        let mut runner = Runner::for_interval(state.spec, step).map_err(|_| Error::Invalid)?;
        apply_engine(&engine, &mut runner)?;
        let (mut fills, mut orders) = (0i64, 0i64);
        let mut activated = false;
        {
            let mut stmt =
                tx.prepare("SELECT time,candle,snapshot FROM bars WHERE run_id=? ORDER BY time")?;
            let mut rows = stmt.query([id])?;
            let mut fill_query =
                tx.prepare("SELECT time,fill,seq FROM fills WHERE run_id=? ORDER BY seq")?;
            let mut recorded = fill_query.query([id])?;
            let mut order_query=tx.prepare("SELECT seq,signal_ms,intent,status,fill_seq FROM orders WHERE run_id=? ORDER BY seq")?;
            let mut journal = order_query.query([id])?;
            let mut prior = None;
            while let Some(row) = rows.next()? {
                let time: i64 = row.get(0)?;
                let bar: Bar = serde_json::from_slice(
                    row.get_ref(1)?.as_blob().map_err(|_| Error::Conflict)?,
                )?;
                if time != bar.open_ms
                    || runner
                        .last()
                        .is_some_and(|last| last.checked_add(step) != Some(time))
                {
                    return Err(Error::Conflict);
                }
                activated |= Some(time) == state.activation_ms;
                runner
                    .advance(&bar, activated)
                    .map_err(|_| Error::Conflict)?;
                if row.get::<_, Vec<u8>>(2)? != serde_json::to_vec(runner.report())? {
                    return Err(Error::Conflict);
                }
                let mut matched = None;
                for fill in runner.take_fills() {
                    let saved = recorded.next()?.ok_or(Error::Conflict)?;
                    if saved.get::<_, i64>(0)? != time
                        || saved.get::<_, i64>(2)? != fills + 1
                        || saved.get::<_, Vec<u8>>(1)? != serde_json::to_vec(&fill)?
                    {
                        return Err(Error::Conflict);
                    }
                    fills += 1;
                    if matches!(
                        fill.reason,
                        Reason::Entry | Reason::Exit | Reason::Rebalance
                    ) {
                        matched = Some(fills);
                    }
                }
                if let Some((status, seq)) = prior.take() {
                    let expected = if matched.is_some() {
                        "filled"
                    } else {
                        "cancelled"
                    };
                    if status != expected || seq != matched {
                        return Err(Error::Conflict);
                    }
                }
                if let Some(intent) = runner.pending() {
                    let saved = journal.next()?.ok_or(Error::Conflict)?;
                    orders += 1;
                    if saved.get::<_, i64>(0)? != orders
                        || saved.get::<_, i64>(1)? != time
                        || saved.get::<_, Vec<u8>>(2)? != serde_json::to_vec(&intent)?
                    {
                        return Err(Error::Conflict);
                    }
                    prior = Some((saved.get::<_, String>(3)?, saved.get::<_, Option<i64>>(4)?));
                }
            }
            if journal.next()?.is_some()
                || recorded.next()?.is_some()
                || prior.is_some_and(|(s, f)| s != "pending" || f.is_some())
            {
                return Err(Error::Conflict);
            }
        }
        let report = runner.report();
        if (runner.count() > 0 && !activated)
            || runner.count() != state.bars
            || runner.last() != state.last_ms
            || orders != state.orders
            || fills != state.fills
            || report.equity != state.equity
            || report.quantity != state.quantity
            || report.cash != state.cash
            || report.fees != state.fees
            || report.max_drawdown != state.drawdown
        {
            return Err(Error::Conflict);
        }
        tx.execute(
            "UPDATE runs SET checkpoint=? WHERE id=? AND owner=?",
            params![serde_json::to_vec(&runner)?, id, user],
        )?;
        tx.commit()?;
        Ok(runner.count())
    }
}
