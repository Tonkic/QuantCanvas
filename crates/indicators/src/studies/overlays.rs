use super::*;
use chrono::{DateTime, Datelike};
fn bands(mid: V, width: V) -> Lines {
    let u = zip(&mid, &width, |a, b| a + b);
    let l = sub(&mid, &width);
    vec![line("Mid", mid), line("Upper", u), line("Lower", l)]
}
fn regression(c: &[f64], n: usize) -> (V, V) {
    let m = (n - 1) as f64 / 2.;
    let d = (0..n).map(|i| (i as f64 - m).powi(2)).sum::<f64>();
    let mut width = vec![NAN; c.len()];
    let mut j = n - 1;
    let v = roll(c, n, |w| {
        let mean = w.iter().sum::<f64>() / n as f64;
        let slope = w
            .iter()
            .enumerate()
            .map(|(i, a)| (a - mean) * (i as f64 - m))
            .sum::<f64>()
            / d;
        width[j] = 2.
            * (w.iter()
                .enumerate()
                .map(|(i, a)| (a - mean - slope * (i as f64 - m)).powi(2))
                .sum::<f64>()
                / n as f64)
                .sqrt();
        j += 1;
        mean + slope * m
    });
    (v, width)
}
fn sessions(b: &[Bar]) -> Vec<i64> {
    let mut gaps: Vec<_> = b
        .windows(2)
        .take(25)
        .map(|w| w[1].open_ms - w[0].open_ms)
        .collect();
    gaps.sort_unstable();
    let step = gaps.get(gaps.len() / 2).copied().unwrap_or(60000);
    b.iter()
        .map(|a| {
            if step < 86_400_000 {
                return a.open_ms.div_euclid(86_400_000);
            }
            let Some(t) = DateTime::from_timestamp_millis(a.open_ms) else {
                return a.open_ms;
            };
            let y = i64::from(t.year());
            if step < 604_800_000 {
                y * 12 + i64::from(t.month0())
            } else {
                y
            }
        })
        .collect()
}
fn vwap(b: &[Bar]) -> Lines {
    let keys = sessions(b);
    let (mut weight, mut mean, mut m2, mut real) = (0., 0., 0., false);
    let mut width = Vec::with_capacity(b.len());
    let mid = map(b.len(), |i| {
        let a = b[i];
        if i == 0 || keys[i] != keys[i - 1] {
            real = false;
            weight = 0.;
            mean = 0.;
            m2 = 0.
        }
        if a.volume > 0. && !real {
            real = true;
            weight = 0.;
            mean = 0.;
            m2 = 0.
        }
        let w = if real { a.volume } else { 1. };
        let price = (a.high + a.low + a.close) / 3.;
        if w > 0. {
            weight += w;
            let diff = price - mean;
            mean += w / weight * diff;
            m2 += w * diff * (price - mean)
        }
        width.push(2. * (m2 / weight).max(0.).sqrt());
        mean
    });
    bands(mid, width)
}
fn pivot(b: &[Bar]) -> Lines {
    let keys = sessions(b);
    let fallback = keys.first() == keys.last();
    let mut out = ["P", "R1", "R2", "S1", "S2"].map(|name| line(name, vec![NAN; b.len()]));
    let mut levels = [NAN; 5];
    let (mut h, mut l) = (f64::NEG_INFINITY, f64::INFINITY);
    for (i, a) in b.iter().enumerate() {
        if i > 0
            && if fallback {
                i.is_multiple_of(20)
            } else {
                keys[i] != keys[i - 1]
            }
        {
            let p = (h + l + b[i - 1].close) / 3.;
            levels = [p, 2. * p - l, p + (h - l), 2. * p - h, p - (h - l)];
            h = a.high;
            l = a.low
        }
        h = h.max(a.high);
        l = l.min(a.low);
        for (s, v) in out.iter_mut().zip(levels) {
            s.values[i] = v
        }
    }
    out.into()
}
fn supertrend(b: &[Bar]) -> Lines {
    let atr = rma(&tr(b), 10);
    let (mut upper, mut lower, mut up) = (NAN, NAN, true);
    let mut pos = vec![NAN; b.len()];
    let mut neg = pos.clone();
    for (i, a) in b.iter().enumerate().skip(9) {
        let m = (a.high + a.low) / 2.;
        let u = m + 3. * atr[i];
        let l = m - 3. * atr[i];
        if i == 9 {
            upper = u;
            lower = l;
            up = a.close >= m
        } else {
            if u < upper || b[i - 1].close > upper {
                upper = u
            }
            if l > lower || b[i - 1].close < lower {
                lower = l
            }
            if up && a.close < lower {
                up = false
            } else if !up && a.close > upper {
                up = true
            }
        }
        if up { pos[i] = lower } else { neg[i] = upper }
    }
    vec![line("Up", pos), line("Down", neg)]
}
fn sar(b: &[Bar]) -> V {
    let mut values = vec![NAN; b.len()];
    if b.len() < 2 {
        return values;
    }
    let mut up = b[1].close >= b[0].close;
    let (mut stop, mut extreme) = if up {
        (b[0].low, b[0].high)
    } else {
        (b[0].high, b[0].low)
    };
    let mut af = 0.02_f64;
    for (i, a) in b.iter().enumerate().skip(1) {
        stop += af * (extreme - stop);
        let p = b[i - 1];
        let q = b[i.saturating_sub(2)];
        stop = if up {
            stop.min(p.low).min(q.low)
        } else {
            stop.max(p.high).max(q.high)
        };
        if (up && a.low < stop) || (!up && a.high > stop) {
            stop = extreme;
            up = !up;
            extreme = if up { a.high } else { a.low };
            af = 0.02
        } else if (up && a.high > extreme) || (!up && a.low < extreme) {
            extreme = if up { a.high } else { a.low };
            af = (af + 0.02).min(0.2)
        }
        values[i] = stop
    }
    values
}
// Interpolate display pivots only; an unconfirmed endpoint moves as more data arrives.
fn zigzag(b: &[Bar]) -> V {
    let Some(first) = b.first() else {
        return vec![];
    };
    let mut pivots = vec![(0, first.close)];
    let (mut h, mut l, mut dir, mut idx, mut ext) = (first.high, first.low, 0, 0, first.close);
    for (i, a) in b.iter().enumerate().skip(1) {
        if dir == 0 {
            if a.high > h {
                h = a.high;
                if (h - l) / l >= 0.05 {
                    pivots[0].1 = l;
                    dir = 1;
                    idx = i;
                    ext = h
                }
            }
            if dir == 0 && a.low < l {
                l = a.low;
                if (h - l) / h >= 0.05 {
                    pivots[0].1 = h;
                    dir = -1;
                    idx = i;
                    ext = l
                }
            }
        } else {
            let (next, opp) = if dir == 1 {
                (a.high, a.low)
            } else {
                (a.low, a.high)
            };
            if (next - ext) * f64::from(dir) >= 0. {
                idx = i;
                ext = next
            } else if (ext - opp) * f64::from(dir) / ext >= 0.05 {
                pivots.push((idx, ext));
                dir = -dir;
                idx = i;
                ext = opp
            }
        }
    }
    if dir != 0 {
        pivots.push((idx, ext))
    }
    let last = b.len() - 1;
    if pivots.last().unwrap().0 < last {
        pivots.push((last, b[last].close))
    }
    let mut out = vec![first.close; b.len()];
    for w in pivots.windows(2) {
        let (i, a) = w[0];
        let (j, z) = w[1];
        for (k, v) in out[i..=j].iter_mut().enumerate() {
            *v = a + (z - a) * k as f64 / (j - i) as f64
        }
    }
    out
}
pub(super) fn compute(id: &str, b: &[Bar], c: &[f64], h: &[f64], l: &[f64]) -> Lines {
    match id {
        "MA" | "EMA" | "SMMA" | "WMA" | "HMA" | "DEMA" | "TEMA" => {
            let periods: &[usize] = match id {
                "MA" => &[5, 10, 30, 60],
                "EMA" => &[6, 12, 20],
                "SMMA" => &[7, 14, 21],
                _ => &[9, 21],
            };
            periods
                .iter()
                .map(|&n| {
                    let v = match id {
                        "MA" => sma(c, n),
                        "EMA" => ema(c, n),
                        "SMMA" => rma(c, n),
                        "WMA" => wma(c, n),
                        "HMA" => wma(
                            &zip(&wma(c, n / 2), &wma(c, n), |a, b| 2. * a - b),
                            n.isqrt(),
                        ),
                        _ => {
                            let a = ema(c, n);
                            let d = ema(&a, n);
                            if id == "DEMA" {
                                zip(&a, &d, |x, y| 2. * x - y)
                            } else {
                                zip(&sub(&a, &d), &ema(&d, n), |x, y| 3. * x + y)
                            }
                        }
                    };
                    line(&format!("{id}{n}"), v)
                })
                .collect()
        }
        "SMA" => one("SMA12/2", smooth(c, 12, 2. / 12.)),
        "BBI" => {
            let avg = [3, 6, 12, 24].map(|n| sma(c, n));
            one(
                id,
                map(c.len(), |i| avg.iter().map(|v| v[i]).sum::<f64>() / 4.),
            )
        }
        "VWMA" => one(id, vwma(c, &volume(b), 20)),
        "VWAP" => vwap(b),
        "ALMA" => {
            let weights = map(9, |i| (-((i as f64 - 6.8).powi(2)) / 4.5).exp());
            let total = weights.iter().sum::<f64>();
            one(
                id,
                roll(c, 9, |w| {
                    w.iter().zip(&weights).map(|(a, b)| a * b).sum::<f64>() / total
                }),
            )
        }
        "KAMA" => {
            let vol = sum(&each(&change(c), f64::abs), 10);
            let mut last = NAN;
            one(
                id,
                map(c.len(), |i| {
                    if i < 10 {
                        return NAN;
                    }
                    if i == 10 {
                        last = c[i - 1]
                    }
                    let er = div((c[i] - c[i - 10]).abs(), vol[i], 0.).clamp(0., 1.);
                    let sc = er * (2. / 3. - 2. / 31.) + 2. / 31.;
                    last += sc * sc * (c[i] - last);
                    last
                }),
            )
        }
        "LSMA" => one(id, regression(c, 25).0),
        "LINREG_CH" => {
            let (v, width) = regression(c, 20);
            bands(v, width)
        }
        "MCGINLEY" => {
            let mut m = 0.;
            one(
                id,
                each(c, |a| {
                    if m <= 0. {
                        m = a
                    } else {
                        m += (a - m) / (8.4 * (a / m).clamp(0.2, 5.).powi(4))
                    }
                    m
                }),
            )
        }
        "ZLEMA" => one(
            id,
            ema(
                &map(
                    c.len(),
                    |i| if i < 10 { c[i] } else { 2. * c[i] - c[i - 10] },
                ),
                21,
            ),
        ),
        "BOLL" => bands(sma(c, 20), each(&stddev(c, 20), |a| 2. * a)),
        "SAR" => one(id, sar(b)),
        "AVP" => {
            let (mut total, mut qty) = (0., 0.);
            one(
                id,
                b.iter()
                    .map(|a| {
                        total += a.volume * a.close;
                        qty += a.volume;
                        div(total, qty, NAN)
                    })
                    .collect(),
            )
        }
        "KC" => bands(ema(c, 20), each(&rma(&tr(b), 10), |a| 2. * a)),
        "DC" | "PRICE_CH" => {
            let shift = usize::from(id == "PRICE_CH");
            let u = lag(&hi(h, 20), shift);
            let d = lag(&lo(l, 20), shift);
            let mid = zip(&u, &d, |a, b| (a + b) / 2.);
            vec![line("Upper", u), line("Mid", mid), line("Lower", d)]
        }
        "ENV" => {
            let m = sma(c, 20);
            let w = each(&m, |a| a * 0.025);
            bands(m, w)
        }
        "SUPERTREND" => supertrend(b),
        "ICHIMOKU" => {
            let a = middle(h, l, 9);
            let d = middle(h, l, 26);
            let span = lag(&zip(&a, &d, |x, y| (x + y) / 2.), 25);
            vec![
                line("转换", a),
                line("基准", d),
                line("先行A", span),
                line("先行B", lag(&middle(h, l, 52), 25)),
                line(
                    "迟行(后绘)",
                    map(c.len(), |i| c.get(i + 25).copied().unwrap_or(NAN)),
                ),
            ]
        }
        "ALLIGATOR" => {
            let m = hl(b);
            [("Jaw", 13, 8), ("Teeth", 8, 5), ("Lips", 5, 3)]
                .into_iter()
                .map(|(s, n, k)| line(s, lag(&rma(&m, n), k)))
                .collect()
        }
        "PIVOT" => pivot(b),
        "ZIGZAG" => one(id, zigzag(b)),
        _ => vec![],
    }
}
