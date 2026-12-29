use super::{Average, Model, Product, Settings, Side, Sizing};
use qc_execution::{Config, Fill, Intent, Report, Simulator};
use qc_indicators::{Atr, MovingAverage};
use qc_market_data::Bar;
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize, Default)]
#[serde(rename_all = "kebab-case")]
pub enum StrategyId {
    #[default]
    SmaCross,
    EmaCross,
    ChannelBreakout,
    PaperTradingRangeBreakout,
    SmcStructure,
    AdxRsi,
    IchimokuCloud,
    BbKeltnerSqueeze,
    ObvRsiBreakout,
    DynamicMacdTrend,
    KeltnerProfitRunner,
    DonchianAtrTrend,
    AbrahamAtrTrend,
    SmaAtrTrailing,
    PaperTimeSeriesMomentum,
    PaperFuturesTimeSeriesMomentum,
    MultiTrendVolTarget,
    PerpetualRegimeMomentum,
    CryptoIntradayMomentum,
    SessionOpeningRangeBreakout,
    AdaptiveIntradayMomentumReversal,
    ConformalPidMomentum,
    VwapVolumePullbackScalper,
    VamoScalper,
    SessionRangeBreakoutScalper,
    VolatilitySqueezeMicroBreakout,
    AdaptiveShortTermReversalScalper,
    IntradaySessionMomentumScalper,
}

impl StrategyId {
    pub fn perpetual_only(self) -> bool {
        matches!(
            self,
            Self::PaperFuturesTimeSeriesMomentum | Self::PerpetualRegimeMomentum
        )
    }
    pub fn classic(self) -> bool {
        matches!(
            self,
            Self::SmaCross
                | Self::EmaCross
                | Self::ChannelBreakout
                | Self::PaperTradingRangeBreakout
        )
    }
    pub fn fixed_quantity(self) -> bool {
        matches!(
            self,
            Self::SmcStructure
                | Self::AdxRsi
                | Self::IchimokuCloud
                | Self::BbKeltnerSqueeze
                | Self::ObvRsiBreakout
                | Self::DynamicMacdTrend
                | Self::KeltnerProfitRunner
                | Self::VwapVolumePullbackScalper
                | Self::VamoScalper
                | Self::SessionRangeBreakoutScalper
                | Self::VolatilitySqueezeMicroBreakout
                | Self::AdaptiveShortTermReversalScalper
        )
    }
}
const fn entry(id: StrategyId, name: &'static str) -> Descriptor {
    Descriptor {
        id,
        name,
        version: "native-1.0.0",
        parameters: &[],
    }
}
#[derive(Serialize)]
pub struct Descriptor {
    pub id: StrategyId,
    pub name: &'static str,
    pub version: &'static str,
    pub parameters: &'static [Parameter],
}
#[derive(Serialize)]
pub struct Parameter {
    pub name: &'static str,
    pub default: f64,
    pub min: f64,
    pub max: f64,
    pub integer: bool,
}
const CROSS: &[Parameter] = &[
    Parameter {
        name: "fast",
        default: 10.,
        min: 2.,
        max: 200.,
        integer: true,
    },
    Parameter {
        name: "slow",
        default: 30.,
        min: 3.,
        max: 500.,
        integer: true,
    },
    Parameter {
        name: "quantity",
        default: 0.1,
        min: 0.000001,
        max: 1_000_000.,
        integer: false,
    },
];
const CHANNEL: &[Parameter] = &[
    Parameter {
        name: "lookback",
        default: 20.,
        min: 2.,
        max: 300.,
        integer: true,
    },
    Parameter {
        name: "buffer",
        default: 0.003,
        min: 0.,
        max: 0.1,
        integer: false,
    },
    Parameter {
        name: "quantity",
        default: 0.1,
        min: 0.000001,
        max: 1e6,
        integer: false,
    },
];
const RANGE: &[Parameter] = &[
    Parameter {
        name: "lookback",
        default: 20.,
        min: 2.,
        max: 365.,
        integer: true,
    },
    Parameter {
        name: "exit_days",
        default: 10.,
        min: 2.,
        max: 365.,
        integer: true,
    },
    Parameter {
        name: "buffer",
        default: 0.003,
        min: 0.,
        max: 0.1,
        integer: false,
    },
    Parameter {
        name: "exposure",
        default: 1.,
        min: 0.05,
        max: 3.,
        integer: false,
    },
];
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Breakout {
    pub lookback: usize,
    pub exit_days: usize,
    pub buffer: f64,
    pub exposure: f64,
}
impl Default for Breakout {
    fn default() -> Self {
        Self {
            lookback: 20,
            exit_days: 10,
            buffer: 0.003,
            exposure: 1.,
        }
    }
}
pub fn catalogue() -> &'static [Descriptor] {
    static ALL: &[Descriptor] = &[
        Descriptor {
            id: StrategyId::SmaCross,
            name: "SMA 双均线",
            version: "1.0.0",
            parameters: CROSS,
        },
        Descriptor {
            id: StrategyId::EmaCross,
            name: "EMA 双均线",
            version: "1.0.0",
            parameters: CROSS,
        },
        Descriptor {
            id: StrategyId::ChannelBreakout,
            name: "高低价通道突破",
            version: "1.0.0",
            parameters: CHANNEL,
        },
        Descriptor {
            id: StrategyId::PaperTradingRangeBreakout,
            name: "论文区间突破",
            version: "1.1.0",
            parameters: RANGE,
        },
        entry(StrategyId::SmcStructure, "SMC 聪明钱 · 结构与流动性"),
        entry(StrategyId::AdxRsi, "ADX + RSI 趋势回撤"),
        entry(StrategyId::IchimokuCloud, "一目均衡云 Ichimoku"),
        entry(StrategyId::BbKeltnerSqueeze, "布林带 / Keltner 挤压"),
        entry(StrategyId::ObvRsiBreakout, "OBV + RSI 量价突破"),
        entry(StrategyId::DynamicMacdTrend, "动态 MACD 趋势"),
        entry(StrategyId::KeltnerProfitRunner, "Keltner 利润跟踪"),
        entry(StrategyId::DonchianAtrTrend, "唐奇安通道 + ATR"),
        entry(StrategyId::AbrahamAtrTrend, "Abraham ATR 趋势"),
        entry(StrategyId::SmaAtrTrailing, "双均线 ATR 移动止损"),
        entry(StrategyId::PaperTimeSeriesMomentum, "论文 · 时间序列动量"),
        entry(
            StrategyId::PaperFuturesTimeSeriesMomentum,
            "论文 · 期货时间序列动量",
        ),
        entry(StrategyId::MultiTrendVolTarget, "多趋势波动率目标"),
        entry(StrategyId::PerpetualRegimeMomentum, "永续 · 市况动量"),
        entry(StrategyId::CryptoIntradayMomentum, "加密货币日内动量"),
        entry(StrategyId::SessionOpeningRangeBreakout, "开盘区间突破"),
        entry(
            StrategyId::AdaptiveIntradayMomentumReversal,
            "自适应日内动量反转",
        ),
        entry(StrategyId::ConformalPidMomentum, "保形预测 PID 动量"),
        entry(StrategyId::VwapVolumePullbackScalper, "VWAP 放量回撤短线"),
        entry(StrategyId::VamoScalper, "VAMO 波动调整动量"),
        entry(StrategyId::SessionRangeBreakoutScalper, "时段区间突破短线"),
        entry(StrategyId::VolatilitySqueezeMicroBreakout, "波动挤压微突破"),
        entry(
            StrategyId::AdaptiveShortTermReversalScalper,
            "自适应短线反转",
        ),
        entry(
            StrategyId::IntradaySessionMomentumScalper,
            "日内时段动量短线",
        ),
    ];
    ALL
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Specification {
    pub id: StrategyId,
    pub settings: Settings,
    pub model: Model,
    pub breakout: Breakout,
    pub smc: crate::SmcSettings,
    pub inputs: crate::Inputs,
}
impl Specification {
    pub fn cross(settings: Settings, model: Model) -> Self {
        let id = match model.average {
            Average::Simple => StrategyId::SmaCross,
            Average::Exponential => StrategyId::EmaCross,
        };
        Self {
            id,
            settings,
            model,
            breakout: Breakout::default(),
            ..Default::default()
        }
    }
    pub fn normalized(mut self) -> Result<Self, &'static str> {
        self.inputs.validate(self.id)?;
        if self.id.perpetual_only() && self.model.product == Product::Spot {
            return Err("该策略仅适用于永续模拟");
        }
        let s = self.settings;
        if !(2..=200).contains(&s.fast)
            || s.slow <= s.fast
            || s.slow > 500
            || !(0.000001..=1e6).contains(&s.quantity)
        {
            return Err("invalid strategy parameters");
        }
        match self.model.sizing {
            Sizing::Exposure(f) if !(f > 0. && f <= 10.) => return Err("invalid exposure"),
            Sizing::AtrRisk(f) if !(f > 0. && f <= 1.) => return Err("invalid risk budget"),
            _ => {}
        }
        self.model.average = match self.id {
            StrategyId::EmaCross => Average::Exponential,
            StrategyId::SmaCross => Average::Simple,
            StrategyId::ChannelBreakout | StrategyId::PaperTradingRangeBreakout => {
                let p = self.breakout;
                let days = self.id == StrategyId::PaperTradingRangeBreakout;
                if !(2..=if days { 365 } else { 300 }).contains(&p.lookback)
                    || !(0.0..=0.1).contains(&p.buffer)
                    || (days
                        && (!(2..=p.lookback).contains(&p.exit_days)
                            || !(0.05..=3.).contains(&p.exposure)))
                {
                    return Err("invalid breakout settings");
                }
                if self.model.sizing != Sizing::Fixed {
                    return Err("breakout has its own sizing");
                }
                Average::Simple
            }
            _ => {
                if self.model.sizing != Sizing::Fixed {
                    return Err("strategy has its own sizing");
                }
                if self.id == StrategyId::SmcStructure {
                    self.smc.validate()?;
                }
                Average::Simple
            }
        };
        Ok(self)
    }
}

pub type Lines = (Option<f64>, Option<f64>);
pub trait Strategy {
    fn on_close(
        &mut self,
        bar: &Bar,
        position: f64,
    ) -> Result<(Lines, Option<Intent>), &'static str>;
}
#[derive(Serialize, Deserialize)]
struct Cross {
    spec: Specification,
    fast: MovingAverage,
    slow: MovingAverage,
    atr: Atr,
    previous: Option<bool>,
}
impl Strategy for Cross {
    fn on_close(
        &mut self,
        bar: &Bar,
        position: f64,
    ) -> Result<(Lines, Option<Intent>), &'static str> {
        let lines = (self.fast.push(bar.close), self.slow.push(bar.close));
        let volatility = self.atr.push(bar);
        if [lines.0, lines.1, volatility]
            .into_iter()
            .flatten()
            .any(|v| !v.is_finite())
        {
            return Err("indicator overflow");
        }
        let (Some(a), Some(b)) = lines else {
            return Ok((lines, None));
        };
        if a == b {
            return Ok((lines, None));
        }
        let above = a > b;
        if self.previous.replace(above).is_none_or(|v| v == above) {
            return Ok((lines, None));
        }
        let side = if above && position <= 0. {
            Side::Buy
        } else if !above
            && position >= 0.
            && (position > 0. || self.spec.model.product != Product::Spot)
        {
            Side::Sell
        } else {
            return Ok((lines, None));
        };
        Ok((
            lines,
            self.spec
                .model
                .signal(side, bar.close, volatility, self.spec.settings.quantity),
        ))
    }
}

#[derive(Serialize, Deserialize)]
enum Builtin {
    Cross(Box<Cross>),
    Channel(Box<super::channel::Channel>),
    Smc(Box<super::smc::Smc>),
    System(Box<super::system::System>),
}
impl Strategy for Builtin {
    fn on_close(&mut self, b: &Bar, q: f64) -> Result<(Lines, Option<Intent>), &'static str> {
        match self {
            Self::Cross(s) => s.on_close(b, q),
            Self::Channel(s) => s.on_close(b, q),
            Self::Smc(s) => s.on_close(b, q),
            Self::System(s) => s.on_close(b, q),
        }
    }
}

/// Only restore from a trusted, versioned local checkpoint, never from an HTTP request.
#[derive(Serialize, Deserialize)]
pub struct Runner {
    sim: Simulator,
    strategy: Builtin,
}
impl Runner {
    pub fn new(spec: Specification) -> Result<Self, &'static str> {
        Self::for_interval(spec, 86_400_000)
    }
    pub fn for_interval(spec: Specification, interval: i64) -> Result<Self, &'static str> {
        let spec = spec.normalized()?;
        let s = spec.settings;
        let sim = Simulator::new(Config {
            product: spec.model.product,
            initial_cash: s.cash,
            fee: s.fee,
            slippage: s.slippage,
        })?;
        let strategy = match spec.id {
            StrategyId::ChannelBreakout | StrategyId::PaperTradingRangeBreakout => {
                Builtin::Channel(Box::new(super::channel::Channel::new(spec, interval)?))
            }
            StrategyId::SmcStructure => {
                Builtin::Smc(Box::new(super::smc::Smc::new(spec, interval)?))
            }
            StrategyId::SmaCross | StrategyId::EmaCross => Builtin::Cross(Box::new(Cross {
                spec,
                fast: MovingAverage::new(spec.model.average, s.fast)?,
                slow: MovingAverage::new(spec.model.average, s.slow)?,
                atr: Atr::new(14)?,
                previous: None,
            })),
            _ => Builtin::System(Box::new(super::system::System::new(spec, interval)?)),
        };
        Ok(Self { sim, strategy })
    }
    pub fn use_legacy_paper_v1(&mut self) {
        self.sim.use_legacy_paper_v1();
    }
    pub fn advance(&mut self, bar: &Bar, active: bool) -> Result<Lines, &'static str> {
        let mut output = Ok((None, None));
        self.sim.advance(bar, |_, bar, position| {
            match self.strategy.on_close(bar, position) {
                Ok((lines, intent)) => {
                    output = Ok(lines);
                    if active { intent } else { None }
                }
                Err(e) => {
                    output = Err(e);
                    None
                }
            }
        })?;
        output
    }
    pub fn marks(&self) -> &[crate::Mark] {
        match &self.strategy {
            Builtin::Smc(s) => &s.marks,
            Builtin::System(s) => &s.marks,
            _ => &[],
        }
    }
    pub fn report(&self) -> &Report {
        self.sim.report()
    }
    pub fn pending(&self) -> Option<Intent> {
        // A protective amendment is checkpoint state, not a new executable order.
        self.sim
            .pending()
            .filter(|intent| !matches!(intent, Intent::Tighten(_)))
    }
    pub fn take_fills(&mut self) -> Vec<Fill> {
        self.sim.take_fills()
    }
    pub fn finish(self) -> Report {
        self.sim.finish()
    }
    pub fn last(&self) -> Option<i64> {
        self.sim.last()
    }
    pub fn count(&self) -> usize {
        self.sim.count()
    }
}
