//! Window-seeded indicators for strategies that intentionally restart smoothing at a fixed lookback.
use qc_market_data::Bar;
pub fn mean(xs: &[f64]) -> f64 {
    xs.iter().sum::<f64>() / xs.len() as f64
}
pub fn deviation(xs: &[f64]) -> f64 {
    let avg = mean(xs);
    (xs.iter().map(|x| (x - avg).powi(2)).sum::<f64>() / xs.len() as f64).sqrt()
}
pub fn bounds(b: &[Bar]) -> (f64, f64) {
    b.iter()
        .fold((f64::NEG_INFINITY, f64::INFINITY), |(h, l), x| {
            (h.max(x.high), l.min(x.low))
        })
}
pub fn tr(a: &Bar, b: &Bar) -> f64 {
    b.high.max(a.close) - b.low.min(a.close)
}
pub fn atr(b: &[Bar], n: usize) -> f64 {
    let mut a = b[..=n].windows(2).map(|p| tr(&p[0], &p[1])).sum::<f64>() / n as f64;
    for p in b[n..].windows(2) {
        a = (a * (n - 1) as f64 + tr(&p[0], &p[1])) / n as f64;
    }
    a
}
pub fn ema(xs: &[f64], n: usize) -> f64 {
    let k = 2. / (n + 1) as f64;
    xs[n..]
        .iter()
        .fold(mean(&xs[..n]), |avg, x| avg + (x - avg) * k)
}
pub fn rsi(b: &[Bar], n: usize) -> f64 {
    let (mut gain, mut loss) = (0., 0.);
    for (i, p) in b.windows(2).enumerate() {
        let d = p[1].close - p[0].close;
        if i >= n {
            gain *= (n - 1) as f64;
            loss *= (n - 1) as f64;
        }
        gain += d.max(0.);
        loss += (-d).max(0.);
        if i + 1 >= n {
            gain /= n as f64;
            loss /= n as f64;
        }
    }
    if gain + loss < 1e-14 {
        0.
    } else {
        100. * (gain / (gain + loss))
    }
}
pub fn adx(b: &[Bar], n: usize) -> f64 {
    let (mut pos, mut neg, mut range, mut value) = (0., 0., 0., 0.);
    for (i, p) in b.windows(2).enumerate() {
        let up = p[1].high - p[0].high;
        let down = p[0].low - p[1].low;
        if i >= n - 1 {
            pos -= pos / n as f64;
            neg -= neg / n as f64;
            range -= range / n as f64;
        }
        if up > 0. && up > down {
            pos += up
        } else if down > 0. && down > up {
            neg += down
        }
        range += tr(&p[0], &p[1]);
        if i < n - 1 {
            continue;
        }
        let dx = if range <= 1e-14 || pos + neg <= 1e-14 {
            0.
        } else {
            100. * ((pos - neg) / (pos + neg)).abs()
        };
        if i < 2 * n - 1 {
            value += dx;
            if i == 2 * n - 2 {
                value /= n as f64;
            }
        } else if pos + neg > 1e-14 {
            value = (value * (n - 1) as f64 + dx) / n as f64;
        }
    }
    value
}
pub fn obv(b: &[Bar]) -> Vec<f64> {
    let mut v = vec![b[0].volume];
    for w in b.windows(2) {
        let d = w[1].close - w[0].close;
        let delta = if d == 0. {
            0.
        } else {
            d.signum() * w[1].volume
        };
        v.push(v.last().unwrap() + delta);
    }
    v
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn known_direction_and_flat_prices() {
        let mut bars: Vec<_> = (0..40)
            .map(|i| {
                let p = 100. + i as f64;
                Bar {
                    open_ms: i,
                    open: p,
                    high: p + 1.,
                    low: p - 1.,
                    close: p,
                    volume: 2.,
                }
            })
            .collect();
        assert_eq!(adx(&bars, 14), 100.);
        assert_eq!(rsi(&bars, 7), 100.);
        assert_eq!(atr(&bars, 14), 2.);
        assert_eq!(obv(&bars)[39], 80.);
        let flat = bars[0];
        bars.fill(flat);
        assert_eq!(adx(&bars, 14), 0.);
        assert_eq!(rsi(&bars, 7), 0.);
        assert_eq!(obv(&bars)[39], 2.);
    }
}
