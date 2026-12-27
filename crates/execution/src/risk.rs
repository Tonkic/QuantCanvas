//! Risk policies operate on opening prices or on a completed bar, never both implicitly.
use crate::{Bracket, Config, Product, Reason, Side, Size};

impl Product {
    pub fn perpetual() -> Self {
        Self::Perpetual {
            leverage: 10.,
            margin: 0.1,
            maintenance: 0.005,
            funding_8h: 0.,
        }
    }
    pub fn exposure_limit(self) -> f64 {
        match self {
            Self::Spot => 1.,
            Self::Perpetual {
                leverage, margin, ..
            } => leverage * margin,
        }
    }
    pub(super) fn liquidation(self, entry: f64, sign: f64) -> Option<f64> {
        match self {
            Self::Spot => None,
            Self::Perpetual {
                leverage,
                maintenance,
                ..
            } => Some(entry * (1. - sign * (1. / leverage - maintenance))),
        }
    }
}

impl Config {
    pub(super) fn validate(self) -> Result<(), &'static str> {
        if !self.initial_cash.is_finite()
            || self.initial_cash <= 0.
            || !(0.0..=0.1).contains(&self.fee)
            || !(0.0..=0.1).contains(&self.slippage)
        {
            return Err("invalid initial cash or costs");
        }
        if let Product::Perpetual {
            leverage,
            margin,
            maintenance,
            funding_8h,
        } = self.product
            && (!(1.0..=100.).contains(&leverage)
                || !(0.0..=1.).contains(&margin)
                || !(0.0..1. / leverage).contains(&maintenance)
                || !(-0.01..=0.01).contains(&funding_8h))
        {
            return Err("invalid leverage, margin or funding");
        }
        Ok(())
    }
    pub(super) fn units(
        self,
        size: Size,
        equity: f64,
        price: f64,
        stop: Option<f64>,
    ) -> Result<f64, &'static str> {
        let cap = equity.max(0.) * self.product.exposure_limit() / price;
        match size {
            Size::Units(q) if q.is_finite() && q > 0. => Ok(q.min(cap)),
            Size::Risk(f) if f > 0. && f <= 1. => {
                let stop = stop.ok_or("risk sizing requires a stop")?;
                let cost =
                    (price - stop).abs() + (price + stop) * self.fee + 2. * price * self.slippage;
                let raw = (equity.max(0.) * f / cost).min(cap);
                Ok((raw * 1e6).floor() / 1e6)
            }
            _ => Err("invalid size or risk fraction"),
        }
    }
}

impl Bracket {
    pub(super) fn valid(self, side: Side, price: f64) -> bool {
        let sign = side.sign();
        self.stop.is_finite()
            && self.stop > 0.
            && sign * (price - self.stop) > 0.
            && self
                .target
                .is_none_or(|t| t.is_finite() && t > 0. && sign * (t - price) > 0.)
    }
}

/// A gap executes at the observed open. During the bar prefer the nearest adverse
/// threshold over a profit target when both could have traded.
pub(super) fn trigger(
    sign: f64,
    bracket: Option<Bracket>,
    liquidation: Option<f64>,
    adverse: f64,
    favorable: f64,
    gap: bool,
) -> Option<(f64, Reason)> {
    let stop = bracket
        .map(|b| b.stop)
        .filter(|v| sign * (adverse - v) <= 0.);
    if let Some(level) = liquidation.filter(|v| sign * (adverse - v) <= 0.)
        && (gap || stop.is_none_or(|s| sign * (s - level) <= 0.))
    {
        return Some((if gap { adverse } else { level }, Reason::Liquidation));
    }
    if let Some(level) = stop {
        return Some(if gap {
            (adverse, Reason::StopGap)
        } else {
            (level, Reason::Stop)
        });
    }
    bracket
        .and_then(|b| b.target)
        .filter(|v| sign * (favorable - v) >= 0.)
        .map(|level| {
            if gap {
                (favorable, Reason::ProfitGap)
            } else {
                (level, Reason::Profit)
            }
        })
}
