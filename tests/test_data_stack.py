from datetime import UTC, datetime, timedelta

from quantcanvas.core import Bar
from quantcanvas.data import DuckDbHistoryQuery, ParquetHistoryStore, bars_to_frame
from quantcanvas.indicator import TalibIndicator, talib_catalogue


def sample_bars() -> list[Bar]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        Bar(
            "BTC/USDT",
            "1m",
            start + timedelta(minutes=index),
            100 + index,
            102 + index,
            99 + index,
            101 + index,
            10,
        )
        for index in range(20)
    ]


def test_polars_parquet_duckdb_roundtrip_and_deduplication(tmp_path) -> None:
    bars = sample_bars()
    assert bars_to_frame([bars[1], bars[0], bars[1]]).height == 2
    store = ParquetHistoryStore(tmp_path)
    assert store.append(bars + [bars[-1]], source="binance") == 20
    loaded = DuckDbHistoryQuery(tmp_path).bars("BTC/USDT", "1m", source="binance")
    assert loaded == bars
    assert store.append(bars, source="binance") == 20
    assert DuckDbHistoryQuery(tmp_path).bars("BTC/USDT", "1m", source="binance") == bars


def test_history_sources_are_isolated_and_latest_query_preserves_order(tmp_path) -> None:
    bars = sample_bars()
    store = ParquetHistoryStore(tmp_path)
    store.append(bars, source="binance")
    altered = [
        Bar(
            bar.symbol,
            bar.timeframe,
            bar.timestamp,
            bar.open + 1,
            bar.high + 1,
            bar.low + 1,
            bar.close + 1,
            bar.volume,
        )
        for bar in bars
    ]
    store.append(altered, source="okx")
    query = DuckDbHistoryQuery(tmp_path)
    assert query.bars("BTC/USDT", "1m", limit=3, source="binance", latest=True) == bars[-3:]
    assert query.bars("BTC/USDT", "1m", limit=3, source="okx", latest=True) == altered[-3:]


def test_talib_adapter_preserves_warmup_alignment() -> None:
    assert "RSI" in talib_catalogue()
    result = TalibIndicator("SMA", {"timeperiod": 3}).compute([1, 2, 3, 4])
    assert result.values == (None, None, 2.0, 3.0)
