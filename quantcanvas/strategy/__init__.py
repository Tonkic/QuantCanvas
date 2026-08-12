from .base import (
    Strategy,
    StrategyAnnotation,
    StrategyContext,
    StrategyDescriptor,
    StrategyParameter,
)
from .discovery import PluginDiagnostic, discover_plugins
from .fmz_trend import (
    DYNAMIC_MACD_TREND_DESCRIPTOR,
    KELTNER_PROFIT_RUNNER_DESCRIPTOR,
    DynamicMacdTrendStrategy,
    KeltnerProfitRunnerStrategy,
)
from .ichimoku import ICHIMOKU_DESCRIPTOR, IchimokuCloudStrategy
from .portfolio_allocation import (
    MULTI_TREND_VOL_TARGET_DESCRIPTOR,
    MultiTrendVolTargetStrategy,
)
from .registry import StrategyRegistry
from .robust_trend import (
    ABRAHAM_ATR_TREND_DESCRIPTOR,
    DONCHIAN_ATR_TREND_DESCRIPTOR,
    SMA_ATR_TRAILING_DESCRIPTOR,
    AbrahamAtrTrendStrategy,
    DonchianAtrTrendStrategy,
    SmaAtrTrailingStrategy,
)
from .sma_cross import SMA_CROSS_DESCRIPTOR, SmaCrossStrategy
from .smc import SMC_STRUCTURE_DESCRIPTOR, SmcStructureStrategy
from .squeeze import BB_KELTNER_SQUEEZE_DESCRIPTOR, BbKeltnerSqueezeStrategy
from .technical import (
    ADX_RSI_DESCRIPTOR,
    CHANNEL_BREAKOUT_DESCRIPTOR,
    AdxRsiStrategy,
    ChannelBreakoutStrategy,
)
from .volume_breakout import OBV_RSI_BREAKOUT_DESCRIPTOR, ObvRsiBreakoutStrategy


def builtin_strategy_registry(*, plugins: bool = True) -> StrategyRegistry:
    registry = StrategyRegistry()
    registry.register(
        MULTI_TREND_VOL_TARGET_DESCRIPTOR,
        lambda config: MultiTrendVolTargetStrategy(**config),
    )
    registry.register(
        SMA_ATR_TRAILING_DESCRIPTOR,
        lambda config: SmaAtrTrailingStrategy(**config),
    )
    registry.register(
        ABRAHAM_ATR_TREND_DESCRIPTOR,
        lambda config: AbrahamAtrTrendStrategy(**config),
    )
    registry.register(
        DONCHIAN_ATR_TREND_DESCRIPTOR,
        lambda config: DonchianAtrTrendStrategy(**config),
    )
    registry.register(
        DYNAMIC_MACD_TREND_DESCRIPTOR,
        lambda config: DynamicMacdTrendStrategy(**config),
    )
    registry.register(
        KELTNER_PROFIT_RUNNER_DESCRIPTOR,
        lambda config: KeltnerProfitRunnerStrategy(**config),
    )
    registry.register(
        SMA_CROSS_DESCRIPTOR,
        lambda config: SmaCrossStrategy(**config),
    )
    registry.register(
        SMC_STRUCTURE_DESCRIPTOR,
        lambda config: SmcStructureStrategy(**config),
    )
    registry.register(
        CHANNEL_BREAKOUT_DESCRIPTOR,
        lambda config: ChannelBreakoutStrategy(**config),
    )
    registry.register(
        ADX_RSI_DESCRIPTOR,
        lambda config: AdxRsiStrategy(**config),
    )
    registry.register(
        ICHIMOKU_DESCRIPTOR,
        lambda config: IchimokuCloudStrategy(**config),
    )
    registry.register(
        BB_KELTNER_SQUEEZE_DESCRIPTOR,
        lambda config: BbKeltnerSqueezeStrategy(**config),
    )
    registry.register(
        OBV_RSI_BREAKOUT_DESCRIPTOR,
        lambda config: ObvRsiBreakoutStrategy(**config),
    )
    if plugins:
        discover_plugins(registry)
    return registry


__all__ = [
    "SmaCrossStrategy",
    "SmcStructureStrategy",
    "AdxRsiStrategy",
    "ChannelBreakoutStrategy",
    "IchimokuCloudStrategy",
    "BbKeltnerSqueezeStrategy",
    "ObvRsiBreakoutStrategy",
    "DynamicMacdTrendStrategy",
    "KeltnerProfitRunnerStrategy",
    "DonchianAtrTrendStrategy",
    "AbrahamAtrTrendStrategy",
    "SmaAtrTrailingStrategy",
    "MultiTrendVolTargetStrategy",
    "Strategy",
    "StrategyAnnotation",
    "StrategyContext",
    "StrategyDescriptor",
    "StrategyParameter",
    "StrategyRegistry",
    "PluginDiagnostic",
    "discover_plugins",
    "builtin_strategy_registry",
]
