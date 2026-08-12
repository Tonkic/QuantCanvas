from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import product
from math import sqrt
from statistics import fmean, pstdev

from quantcanvas.backtest import BacktestConfig, BacktestEngine, BacktestResult
from quantcanvas.data import DuckDbHistoryQuery
from quantcanvas.strategy import MultiTrendVolTargetStrategy, SmcStructureStrategy


@dataclass(frozen=True, slots=True)
class Metrics:
    return_pct: float
    max_drawdown_pct: float
    sharpe: float
    calmar: float
    fills: int
    turnover: float
    exposure: float
    fees: float


def metrics(result: BacktestResult, *, start_at=None) -> Metrics:
    equity_points = [
        point for point in result.equity_curve if start_at is None or point.timestamp >= start_at
    ]
    snapshots = [
        snapshot
        for snapshot in result.snapshots
        if start_at is None or snapshot.timestamp >= start_at
    ]
    fills = [fill for fill in result.fills if start_at is None or fill.timestamp >= start_at]
    equities = [point.equity for point in equity_points]
    returns = [
        right / left - 1
        for left, right in zip(equities, equities[1:], strict=False)
        if left
    ]
    deviation = pstdev(returns) if len(returns) > 1 else 0.0
    sharpe = fmean(returns) / deviation * sqrt(24 * 365) if deviation else 0.0
    calmar = result.return_pct / result.max_drawdown_pct if result.max_drawdown_pct else 0.0
    turnover = sum(fill.notional for fill in fills) / result.initial_cash
    exposure = (
        sum(snapshot.position_quantity != 0 for snapshot in snapshots) / len(snapshots)
        if snapshots
        else 0.0
    )
    return Metrics(
        result.return_pct,
        result.max_drawdown_pct,
        sharpe,
        calmar,
        len(fills),
        turnover,
        exposure,
        sum(fill.fee for fill in fills),
    )


def run(strategy: object, bars: list, *, trade_start_at=None) -> BacktestResult:
    engine = BacktestEngine(
        BacktestConfig(
            initial_cash=100_000,
            fee_rate=0.001,
            slippage_rate=0.0005,
            risk_fraction=0.005,
            max_position_fraction=1,
        )
    )
    return engine.run(bars, strategy, trade_start_at=trade_start_at)  # type: ignore[arg-type]


def score(result: BacktestResult) -> float:
    value = metrics(result)
    if value.fills < 6:
        return -1_000 + value.fills
    return value.return_pct - 0.75 * value.max_drawdown_pct


def main() -> None:
    bars = DuckDbHistoryQuery().bars(
        "BTC/USDT", "1h", limit=100_000, source="binanceus"
    )
    if len(bars) < 1_000:
        raise SystemExit("BTC/USDT 1h history is missing")
    split = int(len(bars) * 0.8)
    train = bars[:split]
    test_start = bars[split].timestamp
    buy_hold_train = (train[-1].close / train[0].close - 1) * 100
    buy_hold_test = (bars[-1].close / bars[split].open - 1) * 100
    buy_hold_full = (bars[-1].close / bars[0].close - 1) * 100

    allocation_candidates = []
    for periods, volatility_window, target, rebalance, minimum_votes in product(
        ((12, 48, 120, 240), (24, 72, 168, 480), (48, 168, 480, 960)),
        (168, 480, 720),
        (0.1, 0.15, 0.2),
        (24, 72, 168),
        (2, 3, 4),
    ):
        config = {
            "trend_fast": periods[0],
            "trend_medium": periods[1],
            "trend_slow": periods[2],
            "trend_long": periods[3],
            "volatility_window": volatility_window,
            "target_volatility": target,
            "rebalance_bars": rebalance,
            "minimum_trend_votes": minimum_votes,
        }
        result = run(MultiTrendVolTargetStrategy(**config), train)
        allocation_candidates.append((score(result), config, metrics(result)))
    allocation_candidates.sort(key=lambda item: item[0], reverse=True)

    smc_candidates = []
    for swing, window, displacement, reward, entry_mode, require_fvg, higher_timeframe in product(
        (2, 3),
        (5, 8, 12),
        (0.3, 0.8),
        (2.0, 3.0),
        ("structure-break", "order-block-retest"),
        (False, True),
        ("off", "4h"),
    ):
        config = {
            "swing_length": swing,
            "setup_window": window,
            "atr_period": 14,
            "displacement_atr": displacement,
            "require_fvg": require_fvg,
            "risk_sizing": True,
            "risk_reward": reward,
            "enable_short": False,
            "entry_mode": entry_mode,
            "require_value_zone": False,
            "minimum_pullbacks": 0,
            "higher_timeframe": higher_timeframe,
        }
        result = run(SmcStructureStrategy(**config), train)
        smc_candidates.append((score(result), config, metrics(result)))
    smc_candidates.sort(key=lambda item: item[0], reverse=True)

    print(
        {
            "bars": len(bars),
            "start": bars[0].timestamp.isoformat(),
            "split": test_start.isoformat(),
            "end": bars[-1].timestamp.isoformat(),
            "buy_hold_pct": {
                "train": buy_hold_train,
                "test": buy_hold_test,
                "full": buy_hold_full,
            },
        }
    )
    for label, candidates, factory in (
        ("allocation", allocation_candidates, MultiTrendVolTargetStrategy),
        ("strict_smc", smc_candidates, SmcStructureStrategy),
    ):
        print(label, "top_train")
        for _, config, value in candidates[:5]:
            print(config, asdict(value))
        best_config = candidates[0][1]
        test_result = run(factory(**best_config), bars, trade_start_at=test_start)
        full_result = run(factory(**best_config), bars)
        print(label, "selected", best_config)
        print(label, "sealed_test", asdict(metrics(test_result, start_at=test_start)))
        print(label, "full", asdict(metrics(full_result)))


if __name__ == "__main__":
    main()
