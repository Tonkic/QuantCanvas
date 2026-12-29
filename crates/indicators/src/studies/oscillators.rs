use super::*;
fn rsi(x: &[f64], n: usize) -> V {
    let diff = change(x);
    let comp = |s: f64| {
        rma(
            &each(&diff, |d| if d.is_finite() { (s * d).max(0.) } else { NAN }),
            n,
        )
    };
    zip(&comp(1.), &comp(-1.), |u, d| div(100. * u, u + d, 50.))
}
fn stochastic(c: &[f64], h: &[f64], l: &[f64], n: usize) -> V {
    let low = lo(l, n);
    zip(&sub(c, &low), &sub(&hi(h, n), &low), |a, b| {
        div(100. * a, b, 50.).clamp(0., 100.)
    })
}
fn stc(x: &[f64]) -> V {
    let low = lo(x, 10);
    let mut prev = 50.;
    let mut s = NAN;
    zip(&sub(x, &low), &sub(&hi(x, 10), &low), |a, b| {
        prev = div(100. * a, b, prev);
        s = if s.is_finite() {
            s + 0.5 * (prev - s)
        } else {
            prev
        };
        s
    })
}
fn directional(id: &str, b: &[Bar]) -> Lines {
    let range = rma(&tr(b), 14);
    let component = |up: bool| {
        let movement = map(b.len(), |i| {
            if i == 0 {
                return 0.;
            }
            let a = b[i].high - b[i - 1].high;
            let d = b[i - 1].low - b[i].low;
            let (v, other) = if up { (a, d) } else { (d, a) };
            if v > other && v > 0. { v } else { 0. }
        });
        zip(&rma(&movement, 14), &range, |a, b| div(100. * a, b, 0.))
    };
    let p = component(true);
    let m = component(false);
    let dx = zip(&p, &m, |a, b| div(100. * (a - b).abs(), a + b, 0.));
    let adx = rma(&dx, 14);
    let mut out = vec![line("+DI", p), line("-DI", m)];
    if id == "DMI" {
        out.push(line("ADXR", zip(&adx, &lag(&adx, 5), |a, b| (a + b) / 2.)))
    }
    out.push(line("ADX", adx));
    out
}
fn energy(id: &str, b: &[Bar]) -> Lines {
    if id == "BRAR" {
        let ratio = |open: bool| {
            let component = |up: bool| {
                sum(
                    &map(b.len(), |i| {
                        let a = b[i];
                        let p = if open {
                            a.open
                        } else {
                            b[i.saturating_sub(1)].close
                        };
                        if up { a.high - p } else { p - a.low }
                    }),
                    26,
                )
            };
            zip(&component(true), &component(false), |a, b| {
                div(100. * a, b, 0.)
            })
        };
        return vec![line("AR", ratio(true)), line("BR", ratio(false))];
    }
    // The previous chart uses a per-candle ratio after a 26-bar warmup.
    let cr = map(b.len(), |i| {
        if i < 25 {
            return NAN;
        }
        let a = b[i - 1];
        let m = (a.high + a.close + a.low + a.open) / 4.;
        div(100. * (b[i].high - m).max(0.), (m - b[i].low).max(0.), 0.)
    });
    let mut out = vec![];
    for n in [10, 20, 40, 60] {
        out.push(line(&format!("MA{n}"), lag(&sma(&cr, n), n * 2 / 5 + 1)))
    }
    out.push(line(id, cr));
    out
}
fn trend(id: &str, b: &[Bar], c: &[f64], h: &[f64], l: &[f64]) -> Lines {
    match id {
        "ADX" | "DMI" => directional(id, b),
        "DMA" => with_ma(id, sub(&sma(c, 10), &sma(c, 50)), 10),
        "TRIX" => {
            let mut values = roc(&ema(&ema(&ema(c, 12), 12), 12), 1);
            if let Some(seed) = values.get_mut(33) {
                *seed = 0.
            }
            with_ma(id, values, 9)
        }
        "CR" | "BRAR" => energy(id, b),
        "AROON" | "AROON_OSC" => {
            let latest = |w: &[f64], sign: f64| {
                let mut k = 0;
                for (i, &a) in w.iter().enumerate() {
                    if sign * a >= sign * w[k] {
                        k = i
                    }
                }
                100. * k as f64 / 14.
            };
            let a = roll(h, 15, |w| latest(w, 1.));
            let d = roll(l, 15, |w| latest(w, -1.));
            if id == "AROON" {
                vec![line("Up", a), line("Down", d)]
            } else {
                one(id, sub(&a, &d))
            }
        }
        "VORTEX" => {
            let s = sum(&tr(b), 14);
            let vi = |x: &[f64], y: &[f64]| {
                zip(
                    &sum(&each(&sub(x, &lag(y, 1)), f64::abs), 14),
                    &s,
                    |a, b| div(a, b, 1.),
                )
            };
            vec![line("VI+", vi(h, l)), line("VI-", vi(l, h))]
        }
        "CHOP" => one(
            id,
            zip(&sum(&tr(b), 14), &sub(&hi(h, 14), &lo(l, 14)), |a, b| {
                if b > 0. && a > 0. {
                    (100. * (a / b).log10() / 14_f64.log10()).clamp(0., 100.)
                } else {
                    50.
                }
            }),
        ),
        "MASS" => {
            let x = ema(&sub(h, l), 9);
            one(id, sum(&zip(&x, &ema(&x, 9), |a, b| div(a, b, 1.)), 25))
        }
        "STC" => one(id, stc(&stc(&sub(&ema(c, 23), &ema(c, 50))))),
        "QSTICK" => one(
            id,
            sma(&b.iter().map(|a| a.close - a.open).collect::<V>(), 8),
        ),
        "VHF" => one(
            id,
            zip(
                &sub(&hi(c, 28), &lo(c, 28)),
                &sum(&each(&change(c), f64::abs), 28),
                |a, b| div(a, b, 0.),
            ),
        ),
        _ => vec![],
    }
}
fn connors(c: &[f64]) -> V {
    let mut run = 0_f64;
    let streak = map(c.len(), |i| {
        if i == 0 {
            return 0.;
        }
        let d = c[i] - c[i - 1];
        run = if d > 0. {
            run.max(0.) + 1.
        } else if d < 0. {
            run.min(0.) - 1.
        } else {
            0.
        };
        run
    });
    let r = rsi(c, 3);
    let s = rsi(&streak, 2);
    let v = roc(c, 1);
    map(c.len(), |i| {
        if i < 100 {
            NAN
        } else {
            let rank = v[i - 100..i].iter().filter(|&&x| x < v[i]).count();
            (r[i] + s[i] + rank as f64) / 3.
        }
    })
}
fn fisher(b: &[Bar]) -> Lines {
    let mid = hl(b);
    let raw = stochastic(&mid, &mid, &mid, 9);
    let (mut prev, mut f) = (0., 0.);
    let x = each(&raw, |v| {
        if !v.is_finite() {
            return NAN;
        }
        prev = (0.66 * (v / 100. - 0.5) + 0.67 * prev).clamp(-0.999, 0.999);
        f = prev.atanh() + 0.5 * f;
        f
    });
    let trigger = lag(&x, 1);
    vec![line("Fisher", x), line("Trigger", trigger)]
}
fn kdj(c: &[f64], h: &[f64], l: &[f64]) -> Lines {
    let (mut k, mut d) = (50., 50.);
    let mut ds = Vec::with_capacity(c.len());
    let ks = each(&stochastic(c, h, l, 9), |a| {
        if !a.is_finite() {
            ds.push(NAN);
            return NAN;
        }
        k = (2. * k + a) / 3.;
        d = (2. * d + k) / 3.;
        ds.push(d);
        k
    });
    let j = zip(&ks, &ds, |a, b| 3. * a - 2. * b);
    vec![line("K", ks), line("D", ds), line("J", j)]
}
pub(super) fn compute(id: &str, b: &[Bar], c: &[f64], h: &[f64], l: &[f64]) -> Lines {
    match id {
        "MACD" => signal(id, sub(&ema(c, 12), &ema(c, 26)), 9, true),
        "RSI" | "BIAS" => [6, 12, 24]
            .into_iter()
            .map(|n| {
                line(
                    &format!("{id}{n}"),
                    if id == "RSI" {
                        // Chart RSI uses rolling sums, unlike the Wilder RSI used by StochRSI.
                        let changes = map(c.len(), |i| c[i] - c[i.saturating_sub(1)]);
                        let gain = sum(&each(&changes, |x| x.max(0.)), n);
                        let loss = sum(&each(&changes, |x| (-x).max(0.)), n);
                        zip(&gain, &loss, |g, l| {
                            if l == 0. {
                                0.
                            } else {
                                100. - 100. / (1. + g / l)
                            }
                        })
                    } else {
                        zip(c, &sma(c, n), |x, m| div(100. * (x - m), m, 0.))
                    },
                )
            })
            .collect(),
        "KDJ" => kdj(c, h, l),
        "CCI" => one(
            id,
            roll(&typical(b), 20, |w| {
                let m = w.iter().sum::<f64>() / 20.;
                let dev = w.iter().map(|v| (v - m).abs()).sum::<f64>() / 20.;
                div(w[19] - m, 0.015 * dev, 0.)
            }),
        ),
        "WR" => [6, 10, 14]
            .into_iter()
            .map(|n| {
                line(
                    &format!("WR{n}"),
                    each(&stochastic(c, h, l, n), |v| v - 100.),
                )
            })
            .collect(),
        "MTM" => with_ma(id, sub(c, &lag(c, 12)), 6),
        "ROC" => {
            let mut v = roc(c, 12);
            if let Some(seed) = v.get_mut(11) {
                *seed = 100. * (c[11] - c[0]) / c[0]
            }
            with_ma(id, v, 6)
        }
        "AO" | "AC" => {
            let m = hl(b);
            let ao = sub(&sma(&m, 5), &sma(&m, 34));
            vec![hist(
                id,
                if id == "AO" {
                    ao
                } else {
                    sub(&ao, &sma(&ao, 5))
                },
            )]
        }
        "PSY" => with_ma(
            id,
            sma(
                &map(
                    c.len(),
                    |i| if i > 0 && c[i] > c[i - 1] { 100. } else { 0. },
                ),
                12,
            ),
            6,
        ),
        "STOCH" | "STOCHRSI" => {
            let raw = if id == "STOCH" {
                stochastic(c, h, l, 14)
            } else {
                let r = rsi(c, 14);
                stochastic(&r, &r, &r, 14)
            };
            let k = sma(&raw, 3);
            let d = sma(&k, 3);
            vec![line("K", k), line("D", d)]
        }
        "UO" => {
            let bp = map(c.len(), |i| {
                if i == 0 {
                    NAN
                } else {
                    c[i] - l[i].min(c[i - 1])
                }
            });
            let range = tr(b);
            let parts =
                [7, 14, 28].map(|n| zip(&sum(&bp, n), &sum(&range, n), |x, y| div(x, y, 0.5)));
            one(
                id,
                map(c.len(), |i| {
                    100. * (4. * parts[0][i] + 2. * parts[1][i] + parts[2][i]) / 7.
                }),
            )
        }
        "TSI" | "CMO" => {
            let d = change(c);
            let smooth = |x: &[f64]| {
                if id == "TSI" {
                    ema(&ema(x, 25), 13)
                } else {
                    sum(x, 9)
                }
            };
            let y = zip(&smooth(&d), &smooth(&each(&d, f64::abs)), |a, b| {
                div(100. * a, b, 0.).clamp(-100., 100.)
            });
            if id == "TSI" {
                signal(id, y, 13, false)
            } else {
                one(id, y)
            }
        }
        "BULLBEAR" => {
            let avg = ema(c, 13);
            let bull = sub(h, &avg);
            let bear = sub(l, &avg);
            let net = zip(&bull, &bear, |a, b| a + b);
            vec![line("Bull", bull), line("Bear", bear), line("Net", net)]
        }
        "COPPOCK" => one(id, wma(&zip(&roc(c, 14), &roc(c, 11), |a, b| a + b), 10)),
        "FISHER" => fisher(b),
        "PPO" => signal(
            id,
            zip(&ema(c, 12), &ema(c, 26), |a, b| div(100. * (a - b), b, 0.)),
            9,
            true,
        ),
        "DPO" => one(id, sub(c, &lag(&sma(c, 21), 11))),
        "KST" => {
            let parts = [(10, 10), (15, 10), (20, 10), (30, 15)].map(|(n, m)| sma(&roc(c, n), m));
            with_ma(
                id,
                map(c.len(), |i| {
                    parts
                        .iter()
                        .enumerate()
                        .map(|(k, v)| (k + 1) as f64 * v[i])
                        .sum()
                }),
                9,
            )
        }
        "SMI" => {
            let ds = |x: &[f64]| ema(&ema(x, 3), 3);
            let d = ds(&sub(c, &middle(h, l, 10)));
            let w = ds(&sub(&hi(h, 10), &lo(l, 10)));
            signal(
                id,
                zip(&d, &w, |a, b| div(200. * a, b, 0.).clamp(-100., 100.)),
                3,
                false,
            )
        }
        "BOP" => with_ma(
            id,
            b.iter()
                .map(|a| div(a.close - a.open, a.high - a.low, 0.))
                .collect(),
            14,
        ),
        "CONNORS_RSI" => one(id, connors(c)),
        _ => trend(id, b, c, h, l),
    }
}
