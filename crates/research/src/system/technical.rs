use super::*;

pub(super) fn length(id: StrategyId, p: &Values) -> Result<usize, &'static str> {
    let n = |k| p.n(k);
    Ok(match id {
        AdxRsi => n("rsi_period").max(n("adx_period") * 2) + 3,
        IchimokuCloud => {
            if !(n("conversion_period") < n("base_period") && n("base_period") < n("span_b_period"))
            {
                return Err("一目周期需要满足：转换线 < 基准线 < 先行 B");
            }
            n("span_b_period").max(n("atr_period") + 1) + n("displacement") + 2
        }
        BbKeltnerSqueeze => n("bb_period").max(n("kc_period")).max(n("atr_period")) + 2,
        ObvRsiBreakout => {
            if p.v("rsi_long") <= 50. || p.v("rsi_short") >= 50. {
                return Err("RSI 阈值须分居 50 两侧");
            }
            (n("lookback") + 1).max(
                n("obv_ema_period")
                    .max(n("rsi_period"))
                    .max(n("atr_period"))
                    + 2,
            )
        }
        _ => unreachable!(),
    })
}

impl System {
    pub(super) fn technical(&mut self, q: f64) -> Option<Intent> {
        let p = &self.p;
        let n = |k| p.n(k);
        let v = |k| p.v(k);
        let bars = self.bars.make_contiguous();
        let b = *bars.last()?;
        let c = b.close;
        let end = bars.len();
        let i = self.count - 1;
        if self.id == IchimokuCloud {
            if end < n("span_b_period") {
                return None;
            }
            let mid = |len| {
                let (hi, lo) = bounds(&bars[end - len..]);
                (hi + lo) / 2.
            };
            let a = mid(n("conversion_period"));
            let base = mid(n("base_period"));
            let d = direction(a - base);
            let prev = self.state.relation;
            if d != 0 {
                self.state.relation = d;
            }
            let shift = n("displacement");
            if end < shift + n("span_b_period") {
                return None;
            }
            let past = |len| {
                let (hi, lo) = bounds(&bars[end - shift - len..end - shift]);
                (hi + lo) / 2.
            };
            let span_a = (past(n("conversion_period")) + past(n("base_period"))) / 2.;
            let span_b = past(n("span_b_period"));
            let (top, bottom) = (span_a.max(span_b), span_a.min(span_b));
            self.lines = (Some(top), Some(bottom));
            if prev == 0 || d == 0 || end <= n("atr_period") {
                return None;
            }
            let vol = atr(&bars[end - n("atr_period") - 1..], n("atr_period"));
            if vol <= 0. {
                return None;
            }
            if prev != d && ((d > 0 && c > top) || (d < 0 && c < bottom)) {
                if q * f64::from(d) < 0. {
                    return Some(Intent::Exit);
                }
                if q == 0. {
                    return self.order(d, c, vol);
                }
            }
            return ((q > 0. && c < bottom) || (q < 0. && c > top)).then_some(Intent::Exit);
        }
        if end < self.limit {
            return None;
        }
        match self.id {
            AdxRsi => {
                let r = rsi(bars, n("rsi_period"));
                let a = adx(bars, n("adx_period"));
                let trend = a >= v("adx_threshold");
                let buy = r <= v("rsi_low");
                let sell = r >= v("rsi_high");
                if trend && buy && q <= 0. {
                    return self.entry(1, None, false);
                }
                if trend && sell && q >= 0. && self.short {
                    return self.entry(-1, None, false);
                }
                ((q > 0. && (sell || !trend)) || (q < 0. && (buy || !trend)))
                    .then_some(Intent::Exit)
            }
            BbKeltnerSqueeze => {
                let xs: Vec<_> = bars.iter().map(|v| v.close).collect();
                let range = &xs[end - n("bb_period")..];
                let mid = mean(range);
                let dev = deviation(range) * v("bb_deviation");
                let (upper, lower) = (mid + dev, mid - dev);
                self.lines = (Some(upper), Some(lower));
                let basis = ema(&xs, n("kc_period"));
                let vol = atr(bars, n("atr_period"));
                if upper < basis + vol * v("kc_atr") && lower > basis - vol * v("kc_atr") {
                    if !self.state.squeeze {
                        self.marks.push(Mark {
                            end: Some(upper),
                            ..Mark::point(i, Kind::Squeeze, true, lower)
                        });
                    }
                    self.state.squeeze = true;
                    return None;
                }
                let released = std::mem::take(&mut self.state.squeeze);
                if q * (c - mid) < 0. {
                    return Some(Intent::Exit);
                }
                if q != 0. || !released || vol <= 0. {
                    return None;
                }
                self.order(
                    if c > upper {
                        1
                    } else if c < lower {
                        -1
                    } else {
                        0
                    },
                    c,
                    vol,
                )
            }
            ObvRsiBreakout => {
                let vol = atr(bars, n("atr_period"));
                if b.volume <= 0. || vol <= 0. {
                    return None;
                }
                let values = obv(bars);
                let avg = ema(&values, n("obv_ema_period"));
                let r = rsi(bars, n("rsi_period"));
                let (hi, lo) = bounds(&bars[end - n("lookback") - 1..end - 1]);
                self.lines = (Some(hi), Some(lo));
                let d = if c > hi {
                    1
                } else if c < lo {
                    -1
                } else {
                    0
                };
                let last = std::mem::replace(&mut self.state.relation, d);
                if q * (r - 50.) < 0. {
                    return Some(Intent::Exit);
                }
                if q != 0.
                    || d == last
                    || d == 0
                    || (values[end - 1] - avg) * f64::from(d) <= 0.
                    || (d > 0 && r < v("rsi_long"))
                    || (d < 0 && r > v("rsi_short"))
                {
                    return None;
                }
                let order = self.order(d, c, vol)?;
                self.marks.push(Mark::point(
                    i,
                    Kind::VolumeBreakout,
                    d > 0,
                    if d > 0 { hi } else { lo },
                ));
                Some(order)
            }
            _ => unreachable!(),
        }
    }
}
