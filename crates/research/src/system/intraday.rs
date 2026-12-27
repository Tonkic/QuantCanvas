use super::*;

pub(super) fn length(id: StrategyId, p: &Values) -> Result<usize, &'static str> {
    let n = |k| p.n(k);
    Ok(match id {
        CryptoIntradayMomentum => {
            if n("observation_hours") + n("holding_hours") >= 24 {
                return Err("观察和持仓须在同一时段内");
            };
            1
        }
        SessionOpeningRangeBreakout => {
            if n("range_hours") + n("maximum_holding_hours") >= 24 {
                return Err("区间和持仓须在同一时段内");
            };
            1
        }
        AdaptiveIntradayMomentumReversal => {
            if n("momentum_lookback") >= n("regime_window") {
                return Err("动量回看必须小于市况窗口");
            };
            n("regime_window")
        }
        ConformalPidMomentum => {
            if n("minimum_calibration") > n("calibration_window") {
                return Err("最小校准数量超过窗口");
            };
            n("prediction_lookback") + 1
        }
        IntradaySessionMomentumScalper => n("volume_window") + 1,
        VamoScalper => n("roc_period").max(n("atr_period")) + n("signal_period") + 1,
        _ => {
            let extra = match id {
                VwapVolumePullbackScalper => {
                    if n("fast_ema") >= n("slow_ema") {
                        return Err("快 EMA 必须小于慢 EMA");
                    };
                    n("slow_ema")
                }
                SessionRangeBreakoutScalper => 0,
                AdaptiveShortTermReversalScalper => n("trend_ema").max(n("zscore_window") + 1),
                VolatilitySqueezeMicroBreakout => n("period"),
                _ => return Err("unknown strategy"),
            };
            extra.max(n("volume_window")).max(n("atr_period")) + 2
        }
    })
}
fn quantile(scores: &VecDeque<f64>, coverage: f64) -> f64 {
    if scores.is_empty() {
        return 0.;
    }
    let mut sorted: Vec<_> = scores.iter().copied().collect();
    let idx = (coverage * sorted.len() as f64) as usize;
    *sorted.select_nth_unstable_by(idx, f64::total_cmp).1
}
fn breakout(c: f64, hi: f64, lo: f64) -> i8 {
    if c > hi {
        1
    } else if c < lo {
        -1
    } else {
        0
    }
}
impl State {
    fn expired(&mut self, q: f64, limit: usize) -> bool {
        self.held = if q == 0. { 0 } else { self.held + 1 };
        if self.held >= limit {
            self.held = 0;
            true
        } else {
            false
        }
    }
    fn start_day(&mut self, b: Bar, start: usize) -> usize {
        let t = b.open_ms / 3_600_000 - start as i64;
        if self.session.replace(t.div_euclid(24)) != Some(t.div_euclid(24)) {
            self.open = b.open;
            self.session_count = 0;
            self.traded = false;
            self.range = None;
            self.pv = 0.;
            self.volume = 0.;
            self.previous_vwap = None;
        }
        t.rem_euclid(24) as usize
    }
    fn accumulate(&mut self, b: Bar) {
        self.range = Some(
            self.range
                .map_or((b.high, b.low), |(h, l)| (h.max(b.high), l.min(b.low))),
        )
    }
}
impl System {
    pub(super) fn intraday(&mut self, q: f64) -> Option<Intent> {
        let p = &self.p;
        let n = |k| p.n(k);
        let v = |k| p.v(k);
        let s = &mut self.state;
        let bars = self.bars.make_contiguous();
        let m = bars.len();
        let b = *bars.last()?;
        let c = b.close;
        match self.id {
            CryptoIntradayMomentum => {
                let hour = s.start_day(b, n("session_start_hour"));
                if hour == n("observation_hours") && !s.traded {
                    s.traded = true;
                    let r = c / s.open - 1.;
                    let threshold = v("return_threshold");
                    if r >= threshold && q <= 0. {
                        return self.target(1);
                    }
                    if r <= -threshold && q >= 0. {
                        return self.target(-1);
                    }
                }
                (hour == n("observation_hours") + n("holding_hours") && q != 0.)
                    .then_some(Intent::Target(0.))
            }
            SessionOpeningRangeBreakout => {
                if s.expired(q, n("maximum_holding_hours")) {
                    return Some(Intent::Target(0.));
                }
                if q != 0. {
                    return None;
                }
                let hour = s.start_day(b, n("session_start_hour"));
                if hour < n("range_hours") {
                    s.accumulate(b);
                    return None;
                }
                let (hi, lo) = s.range?;
                self.lines = (Some(hi), Some(lo));
                if s.traded {
                    return None;
                }
                let d = breakout(
                    c,
                    hi * (1. + v("breakout_buffer")),
                    lo * (1. - v("breakout_buffer")),
                );
                s.traded = d > 0 || d < 0 && self.short;
                self.target(d)
            }
            AdaptiveIntradayMomentumReversal => {
                if s.expired(q, n("maximum_holding_bars")) {
                    return Some(Intent::Target(0.));
                }
                if q != 0. || m < self.limit {
                    return None;
                }
                let xs: Vec<_> = bars.iter().map(|a| a.close).collect();
                let avg = mean(&xs);
                let dev = deviation(&xs);
                let z = if dev > 0. { (c - avg) / dev } else { 0. };
                let mom = c / bars[m - 1 - n("momentum_lookback")].close - 1.;
                let volume = avg_volume(bars, m - 1);
                let k = v("reversal_zscore");
                self.lines = (Some(avg + k * dev), Some(avg - k * dev));
                let d = if mom.abs() >= v("trend_threshold")
                    && (volume <= 0. || b.volume >= volume * v("volume_multiplier"))
                {
                    direction(mom)
                } else if z >= k {
                    -1
                } else if z <= -k {
                    1
                } else {
                    0
                };
                self.target(d)
            }
            ConformalPidMomentum => {
                let coverage = v("coverage");
                if let Some(old) = s.previous {
                    let score = (c / bars[m - 2].close - 1. - old).abs();
                    let miss = !s.scores.is_empty() && score > quantile(&s.scores, coverage);
                    s.offset = (s.offset
                        + v("pid_gain") * ((if miss { 1. } else { 0. }) - (1. - coverage)))
                        .clamp(-0.02, 0.02);
                    s.scores.push_back(score);
                    if s.scores.len() > n("calibration_window") {
                        s.scores.pop_front();
                    }
                }
                if s.expired(q, n("maximum_holding_bars")) {
                    return Some(Intent::Target(0.));
                }
                if m < self.limit {
                    s.previous = Some(0.);
                    return None;
                }
                let pred = c / bars[0].close - 1.;
                s.previous = Some(pred);
                if q != 0. || s.scores.len() < n("minimum_calibration") {
                    return None;
                }
                let gate = (quantile(&s.scores, coverage) + s.offset).max(0.) + v("cost_buffer");
                self.target(breakout(pred, gate, -gate))
            }
            IntradaySessionMomentumScalper => {
                s.start_day(b, n("session_start_hour"));
                s.session_count += 1;
                if s.expired(q, n("holding_bars")) {
                    return Some(Intent::Target(0.));
                }
                if q != 0.
                    || s.traded
                    || s.session_count != n("observation_bars")
                    || m < n("volume_window")
                    || b.volume < avg_volume(bars, m - 1) * v("volume_multiplier")
                {
                    return None;
                }
                let r = c / s.open - 1.;
                let d = if r >= v("return_threshold") {
                    1
                } else if r <= -v("return_threshold") {
                    -1
                } else {
                    0
                };
                s.traded = d > 0 || d < 0 && self.short;
                self.target(d)
            }
            _ => self.scalp(q),
        }
    }
    fn scalp(&mut self, q: f64) -> Option<Intent> {
        let p = &self.p;
        let n = |k| p.n(k);
        let v = |k| p.v(k);
        let s = &mut self.state;
        let bars = self.bars.make_contiguous();
        let m = bars.len();
        let b = *bars.last()?;
        let c = b.close;
        let mut pullback = false;
        if self.id == VwapVolumePullbackScalper {
            s.start_day(b, 0);
            s.pv += (b.high + b.low + c) / 3. * b.volume;
            s.volume += b.volume;
            let vwap = if s.volume > 0. { s.pv / s.volume } else { c };
            pullback = s.previous_vwap.replace(vwap).is_some_and(|last| {
                (bars[m - 2].close / last - 1.).abs() <= v("pullback_tolerance")
            });
            self.lines.0 = Some(vwap);
        }
        if self.id == SessionRangeBreakoutScalper {
            s.start_day(b, n("session_start_hour"));
        }
        if s.expired(q, n("maximum_holding_bars")) {
            return Some(Intent::Exit);
        }
        if q != 0. {
            return None;
        }
        if self.id == SessionRangeBreakoutScalper {
            s.session_count += 1;
            if s.session_count <= n("range_bars") {
                s.accumulate(b);
                return None;
            }
            if s.traded {
                return None;
            }
        }
        if m + 1 < self.limit {
            return None;
        }
        let a = atr(bars, n("atr_period"));
        if a <= 0. {
            return None;
        }
        if self.id == VamoScalper {
            let roc = n("roc_period");
            let period = n("atr_period");
            let mut smooth = qc_indicators::Atr::new(period).ok()?;
            let mut values = Vec::new();
            for (idx, bar) in bars.iter().enumerate() {
                if let Some(vol) = smooth.push(bar)
                    && idx >= roc
                    && vol > 0.
                {
                    values.push(
                        ((bar.close / bars[idx - roc].close - 1.) * 100.)
                            / (vol / bar.close * 100.),
                    );
                }
            }
            if values.len() < n("signal_period") {
                return None;
            }
            let diff = values.last()? - ema(&values, n("signal_period"));
            let prev = s.previous.replace(diff)?;
            if a / c > v("maximum_atr_pct") || diff * prev > 0. {
                return None;
            }
            return self.order(direction(diff), c, a);
        }
        let volume_ok = b.volume >= avg_volume(bars, n("volume_window")) * v("volume_multiplier");
        let d = match self.id {
            SessionRangeBreakoutScalper => {
                let (hi, lo) = s.range?;
                self.lines = (Some(hi), Some(lo));
                if !volume_ok {
                    return None;
                }
                let d = breakout(
                    c,
                    hi * (1. + v("breakout_buffer")),
                    lo * (1. - v("breakout_buffer")),
                );
                s.traded = d > 0 || d < 0 && self.short && c > a * v("target_atr");
                d
            }
            VwapVolumePullbackScalper => {
                let xs: Vec<_> = bars.iter().map(|v| v.close).collect();
                let fast = ema(&xs, n("fast_ema"));
                let slow = ema(&xs, n("slow_ema"));
                self.lines.1 = Some(fast);
                let d = direction(fast - slow);
                if !pullback
                    || !volume_ok
                    || direction(c - fast) != d
                    || direction(c - s.previous_vwap?) != d
                {
                    return None;
                }
                d
            }
            VolatilitySqueezeMicroBreakout => {
                let len = n("period");
                let xs: Vec<_> = bars.iter().map(|v| v.close).collect();
                let window = &xs[m - len..];
                let mid = mean(window);
                let width = deviation(window) * v("bb_deviation");
                let (hi, lo) = (mid + width, mid - width);
                self.lines = (Some(hi), Some(lo));
                let k = ema(&xs, len);
                let range = a * v("kc_atr");
                let inside = hi < k + range && lo > k - range;
                let old = std::mem::replace(&mut s.squeeze, inside);
                if inside || !old || !volume_ok {
                    return None;
                }
                breakout(c, hi, lo)
            }
            AdaptiveShortTermReversalScalper => {
                if !volume_ok {
                    return None;
                }
                let xs: Vec<_> = bars.iter().map(|v| v.close).collect();
                let rs: Vec<_> = xs[m - n("zscore_window") - 1..]
                    .windows(2)
                    .map(|w| w[1] / w[0] - 1.)
                    .collect();
                let dev = deviation(&rs);
                if dev <= 0. {
                    return None;
                }
                let z = (rs.last()? - mean(&rs)) / dev;
                let trend = ema(&xs, n("trend_ema"));
                self.lines.0 = Some(trend);
                if z <= -v("entry_zscore") && c > trend {
                    1
                } else if z >= v("entry_zscore") && c < trend {
                    -1
                } else {
                    0
                }
            }
            _ => unreachable!(),
        };
        self.order(d, c, a)
    }
}
