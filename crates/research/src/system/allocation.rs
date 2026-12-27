use super::*;
const VOTES: [&str; 4] = ["trend_fast", "trend_medium", "trend_slow", "trend_long"];
pub(super) fn length(
    id: StrategyId,
    p: &Values,
    ms: i64,
    day: usize,
) -> Result<usize, &'static str> {
    if id == MultiTrendVolTarget {
        if VOTES.windows(2).any(|w| p.n(w[0]) >= p.n(w[1])) {
            return Err("趋势窗口须严格递增");
        }
        return Ok(p.n("trend_long").max(p.n("volatility_window") + 1));
    }
    if ms < 60_000 || ms % 60_000 != 0 || 86_400_000 % ms != 0 {
        return Err("策略周期必须为整分钟且整除一天");
    }
    let n = p.n("lookback_days");
    Ok(1 + day
        * if id == PaperTimeSeriesMomentum {
            n.max(p.n("volatility_days"))
        } else {
            n + p.n("skip_days")
        })
}
fn sigma(xs: &[f64], periods: usize) -> f64 {
    let mut mean = 0.;
    let mut m2 = 0.;
    for (i, w) in xs.windows(2).enumerate() {
        let r = w[1].ln() - w[0].ln();
        let d = r - mean;
        mean += d / (i + 1) as f64;
        m2 += d * (r - mean);
    }
    (m2 / (xs.len() - 2) as f64 * periods as f64).sqrt()
}
impl System {
    pub(super) fn allocate(&mut self, c: f64) -> Option<Intent> {
        if self.closes.len() == self.limit {
            self.closes.pop_front();
        }
        self.closes.push_back(c);
        let p = &self.p;
        let day = self.per_day;
        let step = if self.id == MultiTrendVolTarget {
            p.n("rebalance_bars")
        } else {
            p.n("rebalance_days") * day
        };
        if self.count < self.limit || !(self.count - self.limit).is_multiple_of(step) {
            return None;
        }
        let xs = self.closes.make_contiguous();
        let last = xs.len() - 1;
        let target = p.v("target_volatility");
        let weight = match self.id {
            MultiTrendVolTarget => {
                let bulls = VOTES
                    .iter()
                    .filter(|k| c > mean(&xs[xs.len() - p.n(k)..]))
                    .count();
                let min = p.n("minimum_trend_votes");
                let votes = if self.short && 4 - bulls >= min {
                    bulls as f64 - 4.
                } else if bulls >= min {
                    bulls as f64
                } else {
                    0.
                };
                let vol = sigma(&xs[last - p.n("volatility_window")..], 24 * 365);
                votes / 4.
                    * if vol > 1e-12 {
                        (target / vol).min(1.)
                    } else {
                        1.
                    }
            }
            PaperTimeSeriesMomentum => {
                let ret = c / xs[last - p.n("lookback_days") * day] - 1.;
                let vol = sigma(&xs[last - p.n("volatility_days") * day..], day * 365);
                if vol <= 1e-12 || (!self.short && ret < 0.) {
                    0.
                } else {
                    f64::from(direction(ret)) * (target / vol).min(p.v("maximum_exposure"))
                }
            }
            PaperFuturesTimeSeriesMomentum => {
                let positive = xs[last - p.n("skip_days") * day] > xs[0];
                let center = (day * p.n("volatility_center_days")) as f64;
                let decay = center / (center + 1.);
                let (mut weight, mut total, mut avg, mut m2) = (1., 0., 0., 0.);
                for w in xs.windows(2).rev() {
                    let r = w[1].ln() - w[0].ln();
                    total += weight;
                    let d = r - avg;
                    avg += weight * d / total;
                    m2 += weight * d * (r - avg);
                    weight *= decay;
                }
                let vol = (m2 / total * (day * 365) as f64).sqrt();
                (if positive { 1. } else { -1. })
                    * (target / vol.max(1e-12)).min(p.v("maximum_exposure"))
            }
            _ => unreachable!(),
        };
        Some(Intent::Target(weight))
    }
}
