use super::*;

pub(super) fn length(id: StrategyId, p: &Values) -> Result<usize, &'static str> {
    let n = |k| p.n(k);
    Ok(match id {
        DynamicMacdTrend => {
            if n("macd_fast_period") >= n("macd_slow_period")
                || n("fast_ema_period") >= n("slow_ema_period")
            {
                return Err("MACD 与 EMA 的快周期必须小于慢周期");
            }
            (n("macd_slow_period") + n("macd_signal_period"))
                .max(n("slow_ema_period"))
                .max(n("atr_period"))
                .max(n("swing_lookback"))
                + 2
        }
        KeltnerProfitRunner => (n("ema_period").max(n("range_ema_period")) + 4).max(26),
        DonchianAtrTrend => {
            n("entry_period")
                .max(n("exit_period"))
                .max(n("atr_period") + 1)
                + 1
        }
        AbrahamAtrTrend => n("channel_period").max(n("atr_period") + 1) + 1,
        SmaAtrTrailing => {
            if n("fast_period") >= n("slow_period") {
                return Err("快速均线必须短于慢速均线");
            }
            n("slow_period").max(n("atr_period") + 1) + 1
        }
        PerpetualRegimeMomentum => {
            if n("fast_ema") >= n("slow_ema")
                || p.v("rsi_short") >= 50.
                || p.v("rsi_long") <= 50.
                || p.v("min_atr_pct") >= p.v("max_atr_pct")
            {
                return Err("永续趋势参数范围错误");
            }
            (n("slow_ema") + 2)
                .max(n("adx_period") * 2 + 2)
                .max(n("rsi_period") + 2)
                .max(n("atr_period") + 2)
                .max(n("breakout_period") + 1)
                .max(n("volume_period") + 1)
        }
        _ => unreachable!(),
    })
}
// TA-style MACD seeds both averages at the first complete slow window.
fn macd(xs: &[f64], fast: usize, slow: usize, signal: usize) -> (f64, f64, f64) {
    let mut a = mean(&xs[slow - fast..slow]);
    let mut b = mean(&xs[..slow]);
    let mut diff = vec![a - b];
    for x in &xs[slow..] {
        a += (x - a) * (2. / (fast + 1) as f64);
        b += (x - b) * (2. / (slow + 1) as f64);
        diff.push(a - b);
    }
    let n = diff.len();
    let old = ema(&diff[..n - 1], signal);
    (
        diff[n - 2] - old,
        diff[n - 1],
        old + (diff[n - 1] - old) * (2. / (signal + 1) as f64),
    )
}
impl System {
    pub(super) fn trend(&mut self, q: f64) -> Option<Intent> {
        let p = &self.p;
        let n = |k| p.n(k);
        let v = |k| p.v(k);
        let bars = self.bars.make_contiguous();
        let m = bars.len();
        let b = *bars.last()?;
        let c = b.close;
        let s = &mut self.state;
        if self.id == KeltnerProfitRunner {
            if q == 0. {
                s.entry = None;
                s.active = false;
            }
            if m < n("ema_period").max(n("range_ema_period")) + 4 {
                return None;
            }
            let mid = ema(
                &bars.iter().map(|a| a.close).collect::<Vec<_>>(),
                n("ema_period"),
            );
            let spread = ema(
                &bars
                    .windows(2)
                    .map(|w| tr(&w[0], &w[1]))
                    .collect::<Vec<_>>(),
                n("range_ema_period"),
            ) * v("channel_multiplier");
            self.lines = (Some(mid + spread), Some(mid - spread));
            if q != 0. {
                let entry = *s.entry.get_or_insert(c);
                let sign = q.signum();
                s.active |= (c - entry * (1. + sign * v("profit_activation_pct"))) * sign >= 0.;
                return ((!s.active && q * (c - mid) < 0.)
                    || (s.active
                        && m >= 25
                        && (c - bars[m - 25].close * (1. - sign * 0.1)) * sign <= 0.))
                    .then_some(Intent::Exit);
            }
            let volume = bars[m - 4].volume + bars[m - 5].volume;
            if volume <= 0. || b.volume + bars[m - 2].volume <= volume * v("volume_multiplier") {
                return None;
            }
            let d = if c > mid + spread {
                1
            } else if c < mid - spread && self.short {
                -1
            } else {
                return None;
            };
            s.entry = Some(c);
            let stop = c * (1. - f64::from(d) * v("hard_stop_pct"));
            return self.entry(d, Some(Bracket { stop, target: None }), false);
        }
        if self.id == SmaAtrTrailing && m >= n("slow_period") {
            let sma =
                |len: usize| bars[m - len..].iter().map(|a| a.close).sum::<f64>() / len as f64;
            let (fast, slow) = (sma(n("fast_period")), sma(n("slow_period")));
            self.lines = (Some(fast), Some(slow));
            if m < self.limit {
                s.previous = Some(fast - slow);
                return None;
            }
            let a = atr(bars, n("atr_period"));
            if a <= 0. {
                return None;
            }
            let prev = s.previous.replace(fast - slow)?;
            let distance = a * v("trailing_atr");
            let d = if self.short && prev >= 0. && fast < slow && q >= 0. {
                -1
            } else if prev <= 0. && fast > slow && q <= 0. && c > distance {
                1
            } else if q != 0. {
                return Some(Intent::Tighten(c - q.signum() * distance));
            } else {
                return None;
            };
            return self.entry(
                d,
                Some(Bracket {
                    stop: c - f64::from(d) * distance,
                    target: None,
                }),
                true,
            );
        }
        if m < self.limit {
            return None;
        }
        let a = atr(bars, n("atr_period"));
        let prev = |len| &bars[m - 1 - len..m - 1];
        if self.id == DynamicMacdTrend {
            let xs: Vec<_> = bars.iter().map(|a| a.close).collect();
            let (fast, slow) = (
                ema(&xs, n("fast_ema_period")),
                ema(&xs, n("slow_ema_period")),
            );
            self.lines = (Some(fast), Some(slow));
            if (c - fast) * q < 0. {
                return Some(Intent::Exit);
            }
            if q != 0. || a < v("minimum_atr") {
                return None;
            }
            let (last, diff, signal) = macd(
                &xs,
                n("macd_fast_period"),
                n("macd_slow_period"),
                n("macd_signal_period"),
            );
            let (high, low) = bounds(&bars[m - n("swing_lookback")..]);
            let buffer = a * v("atr_stop_buffer");
            let (d, stop) = if last <= 0. && diff > signal && diff < 0. && c > fast.max(slow) {
                (1, low - buffer)
            } else if last >= 0. && diff < signal && diff > 0. && c < fast.min(slow) {
                (-1, high + buffer)
            } else {
                return None;
            };
            return self.entry(
                d,
                Some(Bracket { stop, target: None }),
                p.flag("risk_sizing"),
            );
        }
        if a <= 0. {
            return None;
        }
        if self.id == PerpetualRegimeMomentum {
            let xs: Vec<_> = bars.iter().map(|a| a.close).collect();
            let (fast, slow) = (ema(&xs, n("fast_ema")), ema(&xs, n("slow_ema")));
            self.lines = (Some(fast), Some(slow));
            let r = rsi(bars, n("rsi_period"));
            let volume = avg_volume(bars, n("volume_period"));
            let (hi, lo) = bounds(prev(n("breakout_period")));
            let ok = volume > 0.
                && b.volume >= volume * v("volume_multiplier")
                && (v("min_atr_pct")..=v("max_atr_pct")).contains(&(a / c))
                && adx(bars, n("adx_period")) >= v("adx_threshold");
            let long = ok && fast > slow && r >= v("rsi_long") && c > hi;
            let short = ok && fast < slow && r <= v("rsi_short") && c < lo;
            s.above &= long;
            s.below &= short;
            if q * (fast - slow) < 0. || q * (r - 50.) < 0. {
                return Some(Intent::Exit);
            }
            if q != 0. {
                return None;
            }
            let d = if long && !s.above {
                s.above = true;
                1
            } else if short && !s.below {
                s.below = true;
                -1
            } else {
                return None;
            };
            return self.order(d, c, a);
        }
        let (hi, lo, exit_hi, exit_lo, up, down) = if self.id == DonchianAtrTrend {
            let (hi, lo) = bounds(prev(n("entry_period")));
            let (h, l) = bounds(prev(n("exit_period")));
            (hi, lo, h, l, c > hi, c < lo)
        } else {
            let channel = prev(n("channel_period"));
            let width = a * v("channel_atr");
            let hi = channel
                .iter()
                .map(|b| b.close)
                .fold(f64::NEG_INFINITY, f64::max)
                - width;
            let lo = channel
                .iter()
                .map(|b| b.close)
                .fold(f64::INFINITY, f64::min)
                + width;
            let up = c > hi && !s.above;
            let down = c < lo && !s.below;
            s.above = c > hi;
            s.below = c < lo;
            (hi, lo, hi, lo, up, down)
        };
        self.lines = (Some(hi), Some(lo));
        if (q > 0. && c < exit_lo) || (q < 0. && c > exit_hi) {
            return Some(Intent::Exit);
        }
        let d = if up && q == 0. {
            1
        } else if down && q >= 0. {
            -1
        } else {
            return None;
        };
        self.entry(
            d,
            Some(Bracket {
                stop: c - f64::from(d) * a * v("stop_atr"),
                target: None,
            }),
            true,
        )
    }
}
