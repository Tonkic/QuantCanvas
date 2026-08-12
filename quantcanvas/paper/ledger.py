from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from connectors.ccxt.market_data import validate_market_request
from quantcanvas.auth.database import connect, initialize
from quantcanvas.backtest import BacktestConfig, BacktestEngine, BacktestResult
from quantcanvas.core import Bar, bar_close_time
from quantcanvas.strategy import StrategyRegistry, builtin_strategy_registry


def _now() -> str:
    return datetime.now(UTC).isoformat()


class PaperLedger:
    """User-scoped durable input ledger with deterministic execution projections."""

    def __init__(self, registry: StrategyRegistry | None = None) -> None:
        initialize()
        self.registry = registry or builtin_strategy_registry()

    def create_run(
        self,
        user_id: int,
        *,
        name: str,
        market_exchange: str,
        symbol: str,
        timeframe: str,
        strategy_id: str,
        strategy_config: dict[str, Any],
        config: BacktestConfig,
    ) -> dict[str, Any]:
        normalized_config = self.registry.normalize(strategy_id, strategy_config)
        strategy = self.registry.create(strategy_id, normalized_config)
        validate_market_request(market_exchange, symbol, timeframe)
        timestamp = _now()
        with connect() as database:
            cursor = database.execute(
                """INSERT INTO paper_runs
                (user_id,name,market_exchange,symbol,timeframe,strategy_id,strategy_version,
                 strategy_config,
                 initial_cash,fee_rate,slippage_rate,risk_fraction,max_position_fraction,
                 created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    user_id,
                    name.strip(),
                    market_exchange,
                    symbol,
                    timeframe,
                    strategy.descriptor.id,
                    strategy.descriptor.version,
                    json.dumps(normalized_config, separators=(",", ":"), sort_keys=True),
                    config.initial_cash,
                    config.fee_rate,
                    config.slippage_rate,
                    config.risk_fraction,
                    config.max_position_fraction,
                    timestamp,
                    timestamp,
                ),
            )
            run_id = int(cursor.lastrowid)
        return self.get_run(user_id, run_id)

    def list_runs(self, user_id: int) -> list[dict[str, Any]]:
        with connect() as database:
            run_ids = [
                row["id"]
                for row in database.execute(
                    "SELECT id FROM paper_runs WHERE user_id=? ORDER BY id", (user_id,)
                )
            ]
        return [self.get_run(user_id, run_id) for run_id in run_ids]

    def get_run(self, user_id: int, run_id: int) -> dict[str, Any]:
        with connect() as database:
            row = database.execute(
                "SELECT * FROM paper_runs WHERE id=? AND user_id=?", (run_id, user_id)
            ).fetchone()
            if row is None:
                raise KeyError(run_id)
            orders = database.execute(
                "SELECT * FROM paper_orders WHERE run_id=? ORDER BY sequence", (run_id,)
            ).fetchall()
            fills = database.execute(
                "SELECT * FROM paper_fills WHERE run_id=? ORDER BY sequence", (run_id,)
            ).fetchall()
            snapshot = database.execute(
                """SELECT * FROM paper_account_snapshots WHERE run_id=?
                ORDER BY timestamp DESC LIMIT 1""",
                (run_id,),
            ).fetchone()
        return self._serialize_run(row, orders, fills, snapshot)

    def set_status(self, user_id: int, run_id: int, status: str) -> dict[str, Any]:
        if status not in {"running", "stopped"}:
            raise ValueError("paper run status must be running or stopped")
        timestamp = _now()
        with connect() as database:
            row = self._owned_run(database, user_id, run_id)
            if row["status"] == status:
                return self.get_run(user_id, run_id)
            field = "started_at" if status == "running" else "stopped_at"
            database.execute(
                f"UPDATE paper_runs SET status=?,updated_at=?,{field}=? WHERE id=?",  # noqa: S608
                (status, timestamp, timestamp, run_id),
            )
        return self.get_run(user_id, run_id)

    def advance(self, user_id: int, run_id: int, bars: list[Bar]) -> tuple[int, dict[str, Any]]:
        bars.sort(key=lambda item: item.timestamp)
        available_at = datetime.now(UTC)
        if any(bar_close_time(bar) > available_at for bar in bars):
            raise ValueError("paper ledger accepts completed bars only")
        with connect() as database:
            database.execute("BEGIN IMMEDIATE")
            run = self._owned_run(database, user_id, run_id)
            if run["status"] != "running":
                raise RuntimeError("paper run is not running")
            if bars and any(
                bar.symbol != run["symbol"] or bar.timeframe != run["timeframe"] for bar in bars
            ):
                raise ValueError("bar symbol and timeframe must match the paper run")
            accepted = 0
            last_timestamp = database.execute(
                "SELECT MAX(timestamp) FROM paper_bars WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            for bar in bars:
                bar_values = (
                    bar.symbol,
                    bar.timeframe,
                    int(bar.timestamp.timestamp() * 1000),
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close,
                    bar.volume,
                )
                existing = database.execute(
                    "SELECT * FROM paper_bars WHERE run_id=? AND timestamp=?",
                    (run_id, bar_values[2]),
                ).fetchone()
                if existing is not None:
                    existing_values = tuple(existing[key] for key in (
                        "symbol", "timeframe", "timestamp", "open", "high", "low", "close", "volume"
                    ))
                    if existing_values != bar_values:
                        raise ValueError(
                            f"bar conflicts with persisted OHLCV at timestamp {bar_values[2]}"
                        )
                    continue
                if last_timestamp is not None and bar_values[2] <= last_timestamp:
                    raise ValueError(
                        f"late bar cannot rewrite activated paper history: {bar_values[2]}"
                    )
                cursor = database.execute(
                    """INSERT INTO paper_bars
                    (run_id,symbol,timeframe,timestamp,open,high,low,close,volume)
                    VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id,timestamp) DO NOTHING""",
                    (
                        run_id,
                        *bar_values,
                    ),
                )
                accepted += cursor.rowcount
                last_timestamp = bar_values[2]
            if accepted:
                if run["activation_timestamp"] is None:
                    activation_timestamp = max(
                        row["timestamp"]
                        for row in database.execute(
                            "SELECT timestamp FROM paper_bars WHERE run_id=?", (run_id,)
                        )
                    )
                    database.execute(
                        "UPDATE paper_runs SET activation_timestamp=? WHERE id=?",
                        (activation_timestamp, run_id),
                    )
                    run = self._owned_run(database, user_id, run_id)
                all_bars = [
                    self._row_to_bar(row)
                    for row in database.execute(
                        "SELECT * FROM paper_bars WHERE run_id=? ORDER BY timestamp", (run_id,)
                    )
                ]
                result = self._replay(run, all_bars)
                self._replace_projection(database, run, result)
                database.execute(
                    "UPDATE paper_runs SET updated_at=?,last_error=NULL WHERE id=?",
                    (_now(), run_id),
                )
        return accepted, self.get_run(user_id, run_id)

    def _replay(self, run: Any, bars: list[Bar]) -> BacktestResult:
        strategy = self.registry.create(run["strategy_id"], json.loads(run["strategy_config"]))
        if strategy.descriptor.version != run["strategy_version"]:
            raise RuntimeError(
                "strategy version changed; create a new paper run before advancing this ledger"
            )
        trade_start_at = (
            datetime.fromtimestamp(run["activation_timestamp"] / 1000, tz=UTC)
            if run["activation_timestamp"] is not None
            else None
        )
        return BacktestEngine(
            BacktestConfig(
                run["initial_cash"],
                run["fee_rate"],
                run["slippage_rate"],
                run["risk_fraction"],
                run["max_position_fraction"],
            )
        ).run(bars, strategy, trade_start_at=trade_start_at)

    @staticmethod
    def _replace_projection(database: Any, run: Any, result: BacktestResult) -> None:
        run_id = run["id"]
        database.execute("DELETE FROM paper_orders WHERE run_id=?", (run_id,))
        database.execute("DELETE FROM paper_fills WHERE run_id=?", (run_id,))
        database.execute("DELETE FROM paper_account_snapshots WHERE run_id=?", (run_id,))
        fill_ids: dict[int, str] = {}
        for sequence, fill in enumerate(result.fills, start=1):
            fill_id = str(uuid5(NAMESPACE_URL, f"quantcanvas:paper:{run_id}:fill:{sequence}"))
            fill_ids[sequence] = fill_id
            database.execute(
                """INSERT INTO paper_fills
                (id,run_id,sequence,symbol,side,quantity,price,fee,reason,timestamp)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    fill_id,
                    run_id,
                    sequence,
                    fill.symbol,
                    fill.side.value,
                    fill.quantity,
                    fill.price,
                    fill.fee,
                    fill.reason,
                    int(fill.timestamp.timestamp() * 1000),
                ),
            )
        for order in result.orders:
            order_id = str(
                uuid5(NAMESPACE_URL, f"quantcanvas:paper:{run_id}:order:{order.sequence}")
            )
            database.execute(
                """INSERT INTO paper_orders
                (id,run_id,sequence,symbol,action,requested_quantity,stop_loss,take_profit,
                 reason,status,signal_timestamp,fill_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    order_id,
                    run_id,
                    order.sequence,
                    order.intent.symbol,
                    order.intent.action.value,
                    order.intent.quantity,
                    order.intent.stop_loss,
                    order.intent.take_profit,
                    order.intent.reason,
                    order.status,
                    int(order.signal_timestamp.timestamp() * 1000),
                    fill_ids.get(order.fill_sequence or 0),
                ),
            )
        for item in result.snapshots:
            database.execute(
                """INSERT INTO paper_account_snapshots
                (run_id,timestamp,cash,equity,position_quantity,average_price)
                VALUES(?,?,?,?,?,?)""",
                (
                    run_id,
                    int(item.timestamp.timestamp() * 1000),
                    item.cash,
                    item.equity,
                    item.position_quantity,
                    item.average_price,
                ),
            )

    @staticmethod
    def _owned_run(database: Any, user_id: int, run_id: int) -> Any:
        row = database.execute(
            "SELECT * FROM paper_runs WHERE id=? AND user_id=?", (run_id, user_id)
        ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return row

    @staticmethod
    def _row_to_bar(row: Any) -> Bar:
        return Bar.from_milliseconds(
            row["symbol"],
            row["timeframe"],
            [row["timestamp"], row["open"], row["high"], row["low"], row["close"], row["volume"]],
        )

    @staticmethod
    def _serialize_run(
        row: Any,
        orders: list[Any] | tuple[Any, ...] = (),
        fills: list[Any] | tuple[Any, ...] = (),
        snapshot: Any = None,
    ) -> dict[str, Any]:
        cash = snapshot["cash"] if snapshot else row["initial_cash"]
        equity = snapshot["equity"] if snapshot else row["initial_cash"]
        return {
            "id": row["id"],
            "name": row["name"],
            "market_exchange": row["market_exchange"],
            "symbol": row["symbol"],
            "timeframe": row["timeframe"],
            "strategy_id": row["strategy_id"],
            "strategy_version": row["strategy_version"],
            "strategy_config": json.loads(row["strategy_config"]),
            "status": row["status"],
            "last_error": row["last_error"],
            "initial_cash": row["initial_cash"],
            "cash": cash,
            "equity": equity,
            "return_pct": (equity / row["initial_cash"] - 1) * 100,
            "total_fees": sum(item["fee"] for item in fills),
            "last_bar_timestamp": snapshot["timestamp"] if snapshot else None,
            "activation_timestamp": row["activation_timestamp"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "started_at": row["started_at"],
            "stopped_at": row["stopped_at"],
            "position": {
                "symbol": row["symbol"],
                "quantity": snapshot["position_quantity"] if snapshot else 0.0,
                "average_price": snapshot["average_price"] if snapshot else 0.0,
            },
            "orders": [dict(item) for item in orders],
            "fills": [dict(item) for item in fills],
        }
