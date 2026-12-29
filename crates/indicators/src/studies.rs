//! On-demand chart studies over validated OHLCV. NaN means no observation (JSON null).
//! These are presentation series, never the strategy's input: projections can repaint.
use qc_market_data::Bar;
use serde::{Deserialize, Serialize};
use std::sync::LazyLock;
const NAN: f64 = f64::NAN;
mod flow;
mod oscillators;
mod overlays;
pub use flow::{Bin, Profile, profile};
#[derive(Deserialize, Serialize)]
pub struct Definition {
    pub id: String,
    pub name: String,
    pub category: String,
    pub overlay: bool,
}
pub fn catalogue() -> &'static [Definition] {
    static LIST: LazyLock<Vec<Definition>> = LazyLock::new(|| {
        serde_json::from_str(include_str!("catalogue.json")).expect("study catalogue")
    });
    &LIST
}
type V = Vec<f64>;
#[derive(Serialize)]
pub struct Line {
    pub name: String,
    pub values: V,
    pub histogram: bool,
}
type Lines = Vec<Line>;
fn line(name: &str, values: V) -> Line {
    Line {
        name: name.into(),
        values,
        histogram: false,
    }
}
fn hist(name: &str, values: V) -> Line {
    Line {
        histogram: true,
        ..line(name, values)
    }
}
fn one(name: &str, values: V) -> Lines {
    vec![line(name, values)]
}
fn map(len: usize, f: impl FnMut(usize) -> f64) -> V {
    (0..len).map(f).collect()
}
fn each(x: &[f64], f: impl FnMut(f64) -> f64) -> V {
    x.iter().copied().map(f).collect()
}
fn zip(x: &[f64], y: &[f64], mut f: impl FnMut(f64, f64) -> f64) -> V {
    map(x.len(), |i| {
        if x[i].is_finite() && y[i].is_finite() {
            f(x[i], y[i])
        } else {
            NAN
        }
    })
}
fn sub(x: &[f64], y: &[f64]) -> V {
    zip(x, y, |a, b| a - b)
}
fn div(a: f64, b: f64, zero: f64) -> f64 {
    if b == 0. { zero } else { a / b }
}
fn lag(x: &[f64], n: usize) -> V {
    map(x.len(), |i| if i < n { NAN } else { x[i - n] })
}
fn change(x: &[f64]) -> V {
    sub(x, &lag(x, 1))
}
fn roc(x: &[f64], n: usize) -> V {
    zip(x, &lag(x, n), |a, b| div(100. * (a - b), b, 0.))
}
fn roll(x: &[f64], n: usize, mut f: impl FnMut(&[f64]) -> f64) -> V {
    let mut out = vec![NAN; x.len()];
    for (i, w) in x.windows(n).enumerate() {
        if w.iter().all(|v| v.is_finite()) {
            out[i + n - 1] = f(w)
        }
    }
    out
}
fn sum(x: &[f64], n: usize) -> V {
    let (mut s, mut run) = (0., 0usize);
    map(x.len(), |i| {
        if !x[i].is_finite() {
            s = 0.;
            run = 0;
            return NAN;
        }
        run += 1;
        if run < n {
            return NAN;
        }
        if run == n || run.is_multiple_of(512) {
            s = x[i + 1 - n..=i].iter().sum()
        } else {
            s += x[i] - x[i - n]
        }
        s
    })
}
fn sma(x: &[f64], n: usize) -> V {
    each(&sum(x, n), |a| a / n as f64)
}
fn smooth(x: &[f64], n: usize, alpha: f64) -> V {
    let (mut s, mut count, mut v) = (0., 0, NAN);
    each(x, |a| {
        if !a.is_finite() {
            s = 0.;
            count = 0;
            return NAN;
        }
        if v.is_finite() {
            v = alpha * a + (1. - alpha) * v
        } else {
            s += a;
            count += 1;
            if count == n {
                v = s / n as f64
            }
        }
        v
    })
}
fn ema(x: &[f64], n: usize) -> V {
    smooth(x, n, 2. / (n + 1) as f64)
}
fn rma(x: &[f64], n: usize) -> V {
    smooth(x, n, 1. / n as f64)
}
fn wma(x: &[f64], n: usize) -> V {
    roll(x, n, |w| {
        w.iter()
            .enumerate()
            .map(|(i, v)| (i + 1) as f64 * v)
            .sum::<f64>()
            / ((n * (n + 1)) / 2) as f64
    })
}
fn hi(x: &[f64], n: usize) -> V {
    roll(x, n, |w| {
        w.iter().copied().fold(f64::NEG_INFINITY, f64::max)
    })
}
fn lo(x: &[f64], n: usize) -> V {
    roll(x, n, |w| w.iter().copied().fold(f64::INFINITY, f64::min))
}
fn stddev(x: &[f64], n: usize) -> V {
    roll(x, n, |w| {
        let m = w.iter().sum::<f64>() / n as f64;
        (w.iter().map(|v| (v - m).powi(2)).sum::<f64>() / n as f64).sqrt()
    })
}
fn vwma(c: &[f64], v: &[f64], n: usize) -> V {
    let pv = sum(&zip(c, v, |a, b| a * b), n);
    let vol = sum(v, n);
    let avg = sma(c, n);
    map(c.len(), |i| div(pv[i], vol[i], avg[i]))
}
fn signal(name: &str, x: V, n: usize, bar: bool) -> Lines {
    let s = ema(&x, n);
    let mut out = vec![];
    if bar {
        let k = if name == "MACD" { 2. } else { 1. };
        out.push(hist("Hist", zip(&x, &s, |a, b| k * (a - b))))
    }
    out.push(line(name, x));
    out.push(line("Signal", s));
    out
}
fn with_ma(name: &str, x: V, n: usize) -> Lines {
    let s = sma(&x, n);
    vec![line(name, x), line(&format!("MA{n}"), s)]
}
fn tr(b: &[Bar]) -> V {
    map(b.len(), |i| {
        let a = b[i];
        let p = if i == 0 { a.close } else { b[i - 1].close };
        a.high.max(p) - a.low.min(p)
    })
}
fn hl(b: &[Bar]) -> V {
    b.iter().map(|a| (a.high + a.low) / 2.).collect()
}
fn typical(b: &[Bar]) -> V {
    b.iter().map(|a| (a.high + a.low + a.close) / 3.).collect()
}
fn volume(b: &[Bar]) -> V {
    b.iter().map(|a| a.volume).collect()
}
fn middle(h: &[f64], l: &[f64], n: usize) -> V {
    zip(&hi(h, n), &lo(l, n), |a, b| (a + b) / 2.)
}
/// VPVR uses `profile` on the visible slice; here it returns the whole input's three levels.
pub fn calculate(id: &str, b: &[Bar]) -> Result<Lines, &'static str> {
    let def = catalogue()
        .iter()
        .find(|d| d.id == id)
        .ok_or("unknown indicator")?;
    let c: V = b.iter().map(|a| a.close).collect();
    let lines = if matches!(def.category.as_str(), "volume" | "volatility") {
        flow::compute(id, b, &c)
    } else {
        let h: V = b.iter().map(|a| a.high).collect();
        let l: V = b.iter().map(|a| a.low).collect();
        if def.overlay {
            overlays::compute(id, b, &c, &h, &l)
        } else {
            oscillators::compute(id, b, &c, &h, &l)
        }
    };
    if lines.is_empty() {
        return Err("missing indicator formula");
    }
    Ok(lines)
}
