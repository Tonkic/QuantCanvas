//! Confirmed structure only. A mark retains both the origin candle and its confirmation.
use crate::{Product, Side, Specification, Strategy, strategy::Lines};
use qc_execution::{Bracket, Intent, Size};
use qc_indicators::Atr;
use qc_market_data::Bar;
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum EntryMode {
    #[default]
    StructureBreak,
    OrderBlockRetest,
}
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum Bias {
    #[default]
    #[serde(rename = "off")]
    Off,
    #[serde(rename = "5m")]
    M5,
    #[serde(rename = "15m")]
    M15,
    #[serde(rename = "1h")]
    H1,
    #[serde(rename = "4h")]
    H4,
    #[serde(rename = "1d")]
    D1,
}
impl Bias {
    pub const VALUES: [Self; 6] = [Self::Off, Self::M5, Self::M15, Self::H1, Self::H4, Self::D1];
    fn ms(self) -> i64 {
        (match self {
            Self::Off => 0,
            Self::M5 => 5,
            Self::M15 => 15,
            Self::H1 => 60,
            Self::H4 => 240,
            Self::D1 => 1440,
        }) * 60_000
    }
    pub fn label(self) -> &'static str {
        match self {
            Self::Off => "关闭",
            Self::M5 => "5m",
            Self::M15 => "15m",
            Self::H1 => "1h",
            Self::H4 => "4h",
            Self::D1 => "1d",
        }
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct SmcSettings {
    pub swing_length: usize,
    pub setup_window: usize,
    pub atr_period: usize,
    pub displacement_atr: f64,
    pub require_fvg: bool,
    pub risk_sizing: bool,
    pub risk_reward: f64,
    pub risk_fraction: f64,
    pub enable_short: bool,
    pub entry_mode: EntryMode,
    pub require_value_zone: bool,
    pub minimum_pullbacks: usize,
    pub higher_timeframe: Bias,
}
impl Default for SmcSettings {
    fn default() -> Self {
        Self {
            swing_length: 3,
            setup_window: 12,
            atr_period: 14,
            displacement_atr: 0.8,
            require_fvg: false,
            risk_sizing: true,
            risk_reward: 2.,
            risk_fraction: 0.01,
            enable_short: true,
            entry_mode: EntryMode::StructureBreak,
            require_value_zone: false,
            minimum_pullbacks: 0,
            higher_timeframe: Bias::Off,
        }
    }
}
impl SmcSettings {
    pub(crate) fn validate(self) -> Result<(), &'static str> {
        let valid = (1..=20).contains(&self.swing_length)
            && (1..=100).contains(&self.setup_window)
            && (2..=100).contains(&self.atr_period)
            && (0.1..=5.).contains(&self.displacement_atr)
            && (0.5..=10.).contains(&self.risk_reward)
            && self.risk_fraction > 0.
            && self.risk_fraction <= 1.
            && self.minimum_pullbacks <= 4;
        if !valid {
            return Err("invalid SMC parameters");
        }
        Ok(())
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Kind {
    Swing,
    Bos,
    Choch,
    LiquiditySweep,
    Fvg,
    OrderBlock,
    Breaker,
    ValueZone,
    Pullback,
    HtfBias,
    Retest,
    Squeeze,
    VolumeBreakout,
}
impl Kind {
    pub fn label(self, up: bool) -> &'static str {
        match self {
            Self::Swing => {
                if up {
                    "SH"
                } else {
                    "SL"
                }
            }
            Self::Bos => "BOS",
            Self::Choch => "CHoCH",
            Self::LiquiditySweep => "扫掠",
            Self::Fvg => "FVG",
            Self::OrderBlock => "OB",
            Self::Breaker => "Breaker",
            Self::ValueZone => {
                if up {
                    "折价"
                } else {
                    "溢价"
                }
            }
            Self::Pullback => "回撤",
            Self::HtfBias => "HTF",
            Self::Retest => "回测确认",
            Self::Squeeze => "挤压",
            Self::VolumeBreakout => "量价突破",
        }
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct Mark {
    pub index: usize,
    pub origin: usize,
    pub kind: Kind,
    pub up: bool,
    pub price: f64,
    pub end: Option<f64>,
}
impl Mark {
    pub(crate) fn point(index: usize, kind: Kind, up: bool, price: f64) -> Self {
        Self {
            index,
            origin: index,
            kind,
            up,
            price,
            end: None,
        }
    }
}
#[derive(Default, Serialize, Deserialize)]
struct Structure {
    bars: VecDeque<Bar>,
    high: Option<f64>,
    low: Option<f64>,
    high_broken: bool,
    low_broken: bool,
    trend: i8,
}
impl Structure {
    fn confirm(&mut self, b: Bar, n: usize, keep: usize) -> (bool, bool) {
        self.bars.push_back(b);
        if self.bars.len() > keep {
            self.bars.pop_front();
        }
        if self.bars.len() < 2 * n + 1 {
            return (false, false);
        }
        let c = self.bars[self.bars.len() - 1 - n];
        let mut high = true;
        let mut low = true;
        for (i, v) in self.bars.iter().rev().take(2 * n + 1).enumerate() {
            if i != n {
                high &= c.high > v.high;
                low &= c.low < v.low;
            }
        }
        if high {
            self.high = Some(c.high);
            self.high_broken = false;
        }
        if low {
            self.low = Some(c.low);
            self.low_broken = false;
        }
        (high, low)
    }
    fn breaks(&mut self, close: f64) -> [(i8, Kind, f64); 2] {
        let mut out = [(0, Kind::Bos, 0.); 2];
        if let Some(level) = self.high
            && !self.high_broken
            && close > level
        {
            self.high_broken = true;
            out[0] = (
                1,
                if self.trend < 0 {
                    Kind::Choch
                } else {
                    Kind::Bos
                },
                level,
            );
            self.trend = 1;
        }
        if let Some(level) = self.low
            && !self.low_broken
            && close < level
        {
            self.low_broken = true;
            out[1] = (
                -1,
                if self.trend > 0 {
                    Kind::Choch
                } else {
                    Kind::Bos
                },
                level,
            );
            self.trend = -1;
        }
        out
    }
}
#[derive(Clone, Copy, Serialize, Deserialize)]
struct Block {
    d: i8,
    low: f64,
    high: f64,
    created: usize,
}
impl Block {
    fn broken(self, c: f64) -> bool {
        if self.d > 0 {
            c < self.low
        } else {
            c > self.high
        }
    }
}
#[derive(Clone, Copy, Serialize, Deserialize)]
struct Pending {
    block: Block,
    stop: f64,
    pullbacks: usize,
    last_confirmation: Option<usize>,
}
#[derive(Serialize, Deserialize)]
pub(crate) struct Smc {
    p: SmcSettings,
    quantity: f64,
    can_short: bool,
    interval: i64,
    main: Structure,
    higher: Structure,
    bucket: Option<(Bar, i64)>,
    count: usize,
    sweep: Option<(i8, usize, f64)>,
    fvg: Option<(i8, usize)>,
    pending: Option<Pending>,
    #[serde(skip)]
    pub marks: Vec<Mark>,
    // Chart-only zones never decide future orders. Pending retests are checkpointed separately.
    #[serde(skip)]
    blocks: Vec<Block>,
}
impl Smc {
    pub fn new(spec: Specification, interval: i64) -> Result<Self, &'static str> {
        let p = spec.smc;
        p.validate()?;
        let target = p.higher_timeframe.ms();
        if interval <= 0 || target != 0 && (target <= interval || target % interval != 0) {
            return Err("高周期必须大于当前周期且为其整数倍");
        }
        Ok(Self {
            p,
            quantity: spec.settings.quantity,
            can_short: spec.model.product != Product::Spot && p.enable_short,
            interval,
            main: Default::default(),
            higher: Default::default(),
            bucket: None,
            count: 0,
            sweep: None,
            fvg: None,
            pending: None,
            marks: vec![],
            blocks: vec![],
        })
    }
    fn higher(&mut self, b: Bar, i: usize) {
        let ms = self.p.higher_timeframe.ms();
        if ms == 0 {
            return;
        }
        if b.open_ms % ms == 0 {
            self.bucket = Some((b, self.interval));
            return;
        }
        let Some((mut agg, elapsed)) = self.bucket.take() else {
            return;
        };
        if b.open_ms - agg.open_ms != elapsed {
            return;
        }
        agg.high = agg.high.max(b.high);
        agg.low = agg.low.min(b.low);
        agg.close = b.close;
        if elapsed + self.interval < ms {
            self.bucket = Some((agg, elapsed + self.interval));
            return;
        }
        let n = self.p.swing_length;
        self.higher.confirm(agg, n, 2 * n + 1);
        let old = self.higher.trend;
        self.higher.breaks(agg.close);
        if old != self.higher.trend {
            self.marks.push(Mark::point(
                i,
                Kind::HtfBias,
                self.higher.trend > 0,
                b.close,
            ))
        }
    }
    fn allowed(&self, d: i8, q: f64) -> bool {
        (d > 0 || self.can_short)
            && q * f64::from(d) <= 0.
            && (self.p.higher_timeframe == Bias::Off || self.higher.trend == d)
    }
    fn enter(&self, d: i8, c: f64, stop: f64) -> Option<Intent> {
        let target = c + (c - stop) * self.p.risk_reward;
        if target <= 0. || !target.is_finite() {
            return None;
        }
        Some(Intent::Enter {
            side: if d > 0 { Side::Buy } else { Side::Sell },
            size: if self.p.risk_sizing {
                Size::Risk(self.p.risk_fraction)
            } else {
                Size::Units(self.quantity)
            },
            bracket: Some(Bracket {
                stop,
                target: Some(target),
            }),
        })
    }
    fn block(&mut self, d: i8, b: &Bar, i: usize) -> Option<Block> {
        let mut atr = Atr::new(self.p.atr_period).ok()?;
        let mut value = None;
        for v in &self.main.bars {
            value = atr.push(v);
        }
        let v = value?;
        if v <= 0. || (b.close - b.open).abs() < self.p.displacement_atr * v {
            return None;
        }
        let (back, opp) = self
            .main
            .bars
            .iter()
            .rev()
            .enumerate()
            .skip(1)
            .find(|(_, a)| (a.close - a.open) * f64::from(d) < 0.)?;
        let block = Block {
            d,
            low: opp.low,
            high: opp.high,
            created: i,
        };
        self.blocks.push(block);
        self.marks.push(Mark {
            origin: i - back,
            end: Some(opp.high),
            ..Mark::point(i, Kind::OrderBlock, d > 0, opp.low)
        });
        if let (Some(l), Some(h)) = (self.main.low, self.main.high)
            && l < h
        {
            let mid = (l + h) * 0.5;
            self.marks.push(Mark {
                end: Some(if d > 0 { mid } else { h }),
                ..Mark::point(i, Kind::ValueZone, d > 0, if d > 0 { l } else { mid })
            });
        }
        Some(block)
    }
    fn retest(&mut self, i: usize, b: &Bar, q: f64, hi: bool, lo: bool) -> Option<Intent> {
        self.blocks.retain(|zone| {
            if zone.broken(b.close) {
                self.marks.push(Mark {
                    end: Some(zone.high),
                    ..Mark::point(i, Kind::Breaker, zone.d < 0, zone.low)
                });
                false
            } else {
                true
            }
        });
        let mut pending = self.pending.take()?;
        let z = pending.block;
        let d = z.d;
        if i > z.created + self.p.setup_window || z.broken(b.close) {
            return None;
        }
        let n = self.p.swing_length;
        if self.p.minimum_pullbacks > 0 && i > z.created + n && (if d > 0 { lo } else { hi }) {
            pending.pullbacks += 1;
            pending.last_confirmation = Some(i);
            let a = self.main.bars[self.main.bars.len() - 1 - n];
            self.marks.push(Mark {
                origin: i - n,
                ..Mark::point(i, Kind::Pullback, d > 0, if d > 0 { a.low } else { a.high })
            });
        }
        self.pending = Some(pending);
        if pending.pullbacks < self.p.minimum_pullbacks
            || pending.last_confirmation == Some(i)
            || !self.allowed(d, q)
            || (if d > 0 {
                b.low > z.high
            } else {
                b.high < z.low
            })
        {
            return None;
        }
        if self.p.require_value_zone
            && (b.close - (self.main.high? + self.main.low?) * 0.5) * f64::from(d) > 0.
        {
            return None;
        }
        let entry = self.enter(
            d,
            b.close,
            if d > 0 {
                pending.stop.min(z.low)
            } else {
                pending.stop.max(z.high)
            },
        )?;
        self.pending = None;
        self.marks
            .push(Mark::point(i, Kind::Retest, d > 0, b.close));
        Some(entry)
    }
    fn step(&mut self, b: &Bar, q: f64) -> Option<Intent> {
        let i = self.count;
        self.count += 1;
        self.marks.clear();
        self.higher(*b, i);
        let n = self.p.swing_length;
        let (hi, lo) = self
            .main
            .confirm(*b, n, (2 * n + 1).max(self.p.atr_period + 1));
        if self.main.bars.len() >= 3 {
            let first = self.main.bars[self.main.bars.len() - 3];
            let gap = if b.low > first.high {
                Some((1, first.high, b.low))
            } else if b.high < first.low {
                Some((-1, b.high, first.low))
            } else {
                None
            };
            if let Some((d, l, h)) = gap {
                self.fvg = Some((d, i));
                self.marks.push(Mark {
                    end: Some(h),
                    ..Mark::point(i, Kind::Fvg, d > 0, l)
                });
            }
        }
        for (confirmed, up, level) in [(hi, true, self.main.high), (lo, false, self.main.low)] {
            if confirmed && let Some(price) = level {
                self.marks.push(Mark {
                    origin: i - n,
                    ..Mark::point(i, Kind::Swing, up, price)
                });
            }
        }
        let mut swept = None;
        for (d, level, extreme) in [(1, self.main.low, b.low), (-1, self.main.high, b.high)] {
            if let Some(price) = level
                && (price - extreme) * f64::from(d) > 0.
                && (b.close - price) * f64::from(d) > 0.
            {
                self.marks
                    .push(Mark::point(i, Kind::LiquiditySweep, d > 0, price));
                swept.get_or_insert((d, i, extreme));
            }
        }
        if let Some(entry) = self.retest(i, b, q, hi, lo) {
            return Some(entry);
        }
        if swept.is_some() {
            self.sweep = swept;
        }
        let breaks = self.main.breaks(b.close);
        for (d, kind, price) in breaks {
            if d != 0 {
                self.marks.push(Mark::point(i, kind, d > 0, price));
            }
        }
        if let Some((d, at, stop)) = self.sweep
            && i - at <= self.p.setup_window
            && self.allowed(d, q)
            && breaks.iter().any(|v| v.0 == d)
        {
            let gap = self.fvg.is_some_and(|(side, k)| side == d && k >= at);
            if !self.p.require_fvg || gap {
                self.sweep = None;
                let zone = if gap { self.block(d, b, i) } else { None };
                if self.p.entry_mode == EntryMode::OrderBlockRetest {
                    if let Some(block) = zone {
                        self.pending = Some(Pending {
                            block,
                            stop,
                            pullbacks: 0,
                            last_confirmation: None,
                        });
                    }
                    return None;
                }
                return self.enter(d, b.close, stop);
            }
        }
        breaks
            .iter()
            .any(|v| f64::from(v.0) * q < 0.)
            .then_some(Intent::Exit)
    }
}
impl Strategy for Smc {
    fn on_close(&mut self, b: &Bar, q: f64) -> Result<(Lines, Option<Intent>), &'static str> {
        let signal = self.step(b, q);
        Ok(((self.main.high, self.main.low), signal))
    }
}
