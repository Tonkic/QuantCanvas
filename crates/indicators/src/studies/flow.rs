use super::*;
#[derive(Default, Serialize)]
pub struct Bin {
    pub low: f64,
    pub high: f64,
    pub buy: f64,
    pub sell: f64,
}
impl Bin {
    pub fn total(&self) -> f64 {
        self.buy + self.sell
    }
}
#[derive(Default, Serialize)]
pub struct Profile {
    pub bins: Vec<Bin>,
    pub max: f64,
    pub poc: f64,
    pub vah: f64,
    pub val: f64,
}
fn buy_ratio(a: &Bar) -> f64 {
    if a.high > a.low {
        ((a.close - a.low) / (a.high - a.low)).clamp(0., 1.)
    } else if a.close >= a.open {
        1.
    } else {
        0.
    }
}
/// Split estimated volume in proportion to each bin's overlap with the candle.
pub fn profile(b: &[Bar]) -> Profile {
    let low = b.iter().map(|a| a.low).fold(f64::INFINITY, f64::min);
    let high = b.iter().map(|a| a.high).fold(f64::NEG_INFINITY, f64::max);
    if b.is_empty() || !b.iter().any(|a| a.volume > 0.) {
        return Profile::default();
    }
    let n = if high > low { 28 } else { 1 };
    let step = (high - low) / n as f64;
    let mut bins: Vec<_> = (0..n)
        .map(|i| Bin {
            low: low + step * i as f64,
            high: if i + 1 == n {
                high
            } else {
                low + step * (i + 1) as f64
            },
            ..Default::default()
        })
        .collect();
    let index = |p: f64| {
        if n == 1 {
            0
        } else {
            (((p - low) / step) as usize).min(n - 1)
        }
    };
    for a in b {
        let r = buy_ratio(a);
        for bin in &mut bins[index(a.low)..=index(a.high)] {
            let vol = if a.high == a.low {
                a.volume
            } else {
                a.volume * (a.high.min(bin.high) - a.low.max(bin.low)).max(0.) / (a.high - a.low)
            };
            bin.buy += r * vol;
            bin.sell += (1. - r) * vol
        }
    }
    let mut peak = 0;
    for (i, v) in bins.iter().enumerate() {
        if v.total() > bins[peak].total() {
            peak = i
        }
    }
    let target = 0.7 * bins.iter().map(Bin::total).sum::<f64>();
    let max = bins[peak].total();
    let (mut left, mut right, mut acc) = (peak, peak, max);
    while acc < target && (left > 0 || right + 1 < n) {
        if left == 0 || right + 1 < n && bins[right + 1].total() >= bins[left - 1].total() {
            right += 1;
            acc += bins[right].total()
        } else {
            left -= 1;
            acc += bins[left].total()
        }
    }
    Profile {
        max,
        poc: (bins[peak].low + bins[peak].high) / 2.,
        val: bins[left].low,
        vah: bins[right].high,
        bins,
    }
}
fn cumulative(v: &[f64]) -> V {
    let mut acc = 0.;
    each(v, |x| {
        if x.is_finite() {
            acc += x
        }
        acc
    })
}
fn volatility(id: &str, b: &[Bar], c: &[f64]) -> Lines {
    let result = match id {
        "TR" => tr(b),
        "ATR" => rma(&tr(b), 14),
        "NATR" => zip(&rma(&tr(b), 14), c, |a, p| div(100. * a, p, 0.)),
        "STDDEV" => stddev(c, 20),
        "BBW" => zip(&stddev(c, 20), &sma(c, 20), |s, m| div(4. * s, m.abs(), 0.)),
        "BBP" => zip(&sub(c, &sma(c, 20)), &stddev(c, 20), |x, s| {
            0.5 + div(x, 4. * s, 0.)
        }),
        "HV" => each(&stddev(&zip(c, &lag(c, 1), |a, p| (a / p).ln()), 10), |a| {
            a * 100. * 252_f64.sqrt()
        }),
        "CHAIKIN_VOL" => roc(
            &ema(&b.iter().map(|a| a.high - a.low).collect::<V>(), 10),
            10,
        ),
        "ULCER" => each(
            &sma(&zip(c, &hi(c, 14), |a, h| (100. * (a - h) / h).powi(2)), 14),
            f64::sqrt,
        ),
        "RVI" => {
            let s = stddev(c, 10);
            let delta = change(c);
            let component = |sign: f64| {
                rma(
                    &zip(&s, &delta, |v, d| if d * sign > 0. { v } else { 0. }),
                    14,
                )
            };
            zip(&component(1.), &component(-1.), |u, d| {
                div(100. * u, u + d, 50.)
            })
        }
        _ => return vec![],
    };
    one(id, result)
}
pub(super) fn compute(id: &str, b: &[Bar], c: &[f64]) -> Lines {
    if id == "VPVR" {
        let p = profile(b);
        return [("POC", p.poc), ("VAH", p.vah), ("VAL", p.val)]
            .into_iter()
            .map(|(name, v)| {
                let mut x = vec![NAN; b.len()];
                if p.max > 0.
                    && let Some(last) = x.last_mut()
                {
                    *last = v
                }
                line(name, x)
            })
            .collect();
    }
    let v = volume(b);
    let len = c.len();
    match id {
        "VOL" => vec![
            hist("Vol", v.clone()),
            line("MA5", sma(&v, 5)),
            line("MA10", sma(&v, 10)),
            line("MA20", sma(&v, 20)),
        ],
        "OBV" => with_ma(
            id,
            cumulative(&zip(&change(c), &v, |x, y| {
                if x == 0. { 0. } else { x.signum() * y }
            })),
            30,
        ),
        "PVT" => {
            let returns = roc(c, 1);
            let weighted = cumulative(&zip(&returns, &v, |r, v| v * r / 100.));
            let legacy = cumulative(&zip(&returns, &v, |r, v| div(r, 100. * v, 0.)));
            vec![line("PVT ×量", weighted), line("旧版 ÷量", legacy)]
        }
        "EMV" => {
            let delta = change(&hl(b));
            let raw = map(len, |i| {
                if i == 0 {
                    NAN
                } else {
                    div(delta[i] * (b[i].high - b[i].low) * 1e8, v[i], 0.)
                }
            });
            with_ma(id, raw, 14)
        }
        "VR" => {
            let d = map(len, |i| c[i] - c[i.saturating_sub(1)]);
            let pos = sum(
                &zip(&d, &v, |d, v| {
                    if d > 0. {
                        v
                    } else if d == 0. {
                        v / 2.
                    } else {
                        0.
                    }
                }),
                26,
            );
            let total = sum(&v, 26);
            with_ma(id, zip(&pos, &total, |p, t| div(100. * p, t - p, 0.)), 6)
        }
        "MFI" => {
            let p = typical(b);
            let d = change(&p);
            let comp = |sign: f64| {
                sum(
                    &map(len, |i| {
                        if i == 0 {
                            NAN
                        } else if sign * d[i] > 0. {
                            p[i] * v[i]
                        } else {
                            0.
                        }
                    }),
                    14,
                )
            };
            one(
                id,
                zip(&comp(1.), &comp(-1.), |a, b| div(100. * a, a + b, 50.)),
            )
        }
        "CMF" | "ADL" | "CHO" => {
            let flow: V = b
                .iter()
                .map(|a| div((a.close - a.low) - (a.high - a.close), a.high - a.low, 0.) * a.volume)
                .collect();
            if id == "CMF" {
                return one(
                    id,
                    zip(&sum(&flow, 20), &sum(&v, 20), |x, y| {
                        div(x, y, 0.).clamp(-1., 1.)
                    }),
                );
            }
            let a = cumulative(&flow);
            one(
                id,
                if id == "CHO" {
                    sub(&ema(&a, 3), &ema(&a, 10))
                } else {
                    a
                },
            )
        }
        "EFI" => one(id, ema(&zip(&change(c), &v, |a, b| a * b), 13)),
        "KVO" => {
            let signed = zip(
                &change(&typical(b)),
                &v,
                |d, v| if d >= 0. { v } else { -v },
            );
            signal(id, sub(&ema(&signed, 34), &ema(&signed, 55)), 13, false)
        }
        "VROC" => one(id, roc(&v, 14)),
        "PVO" => signal(
            id,
            zip(&ema(&v, 12), &ema(&v, 26), |a, b| {
                div(100. * (a - b), b, 0.)
            }),
            9,
            true,
        ),
        "NVI" | "PVI" => {
            let mut value = 1000.;
            let sign = if id == "PVI" { 1. } else { -1. };
            let x = map(len, |i| {
                if i > 0 && (v[i] - v[i - 1]) * sign > 0. {
                    value *= c[i] / c[i - 1]
                }
                value
            });
            signal(id, x, 21, false)
        }
        "VW_MACD" => signal(id, sub(&vwma(c, &v, 12), &vwma(c, &v, 26)), 9, true),
        "CVD" | "VOL_DELTA" => {
            let delta: V = b
                .iter()
                .map(|a| a.volume * (2. * buy_ratio(a) - 1.))
                .collect();
            if id == "CVD" {
                signal(id, cumulative(&delta), 14, false)
            } else {
                let ma = sma(&delta, 14);
                vec![hist("Delta", delta), line("MA14", ma)]
            }
        }
        _ => volatility(id, b, c),
    }
}
