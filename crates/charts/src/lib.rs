//! Viewport math is independent of the windowing and rendering backend.
use qc_market_data::Bar;
use std::ops::Range;

#[derive(Debug)]
pub struct Viewport {
    total: usize,
    start: usize,
    count: usize,
}

impl Viewport {
    pub fn latest(total: usize) -> Self {
        let count = total.min(140);
        Self {
            total,
            start: total - count,
            count,
        }
    }
    pub fn range(&self) -> Range<usize> {
        self.start..self.start + self.count
    }
    pub fn pan(&mut self, bars: isize) {
        self.start = self
            .start
            .saturating_add_signed(bars)
            .min(self.total - self.count);
    }
    pub fn zoom(&mut self, factor: f32, anchor: f32) {
        let span = (self.count as f32 * factor).round() as usize;
        let next = span.clamp(12, 2048).min(self.total);
        let shift = ((self.count as f32 - next as f32) * anchor.clamp(0., 1.)).round();
        self.count = next;
        self.pan(shift as isize);
    }
    pub fn at(&self, fraction: f32) -> Option<usize> {
        if self.count == 0 {
            return None;
        }
        Some(self.start + ((fraction * self.count as f32) as usize).min(self.count - 1))
    }
}

pub struct Scale {
    pub min: f64,
    pub max: f64,
    pub volume: f64,
}

impl Scale {
    pub fn visible(bars: &[Bar]) -> Option<Self> {
        let first = bars.first()?;
        let mut scale = Self {
            min: first.low,
            max: first.high,
            volume: 0.,
        };
        for b in bars {
            scale.min = scale.min.min(b.low);
            scale.max = scale.max.max(b.high);
            scale.volume = scale.volume.max(b.volume);
        }
        let padding = ((scale.max - scale.min) * 0.08).max(scale.max * 0.00001);
        scale.min -= padding;
        scale.max += padding;
        Some(scale)
    }
    pub fn y(&self, value: f64) -> f32 {
        ((self.max - value) / (self.max - self.min)) as f32
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pan_is_bounded_and_zoom_stays_under_pointer() {
        let mut v = Viewport::latest(1_000_000);
        v.pan(-30);
        let anchor = v.at(0.3);
        v.zoom(0.5, 0.3);
        assert_eq!(v.at(0.3), anchor);
        v.pan(isize::MAX);
        assert_eq!(v.at(1.), Some(999_999));
        v.zoom(100., 1.);
        assert_eq!(v.range().len(), 2048);
        v.pan(isize::MIN);
        assert_eq!(v.range().start, 0);
    }
    #[test]
    fn flat_or_empty_series() {
        let mut v = Viewport::latest(0);
        v.zoom(2., 0.5);
        assert_eq!(v.at(0.), None);
        let b = Bar {
            open_ms: 0,
            open: 1.,
            high: 1.,
            low: 1.,
            close: 1.,
            volume: 0.,
        };
        let scale = Scale::visible(&[b]).unwrap();
        assert!((scale.y(1.) - 0.5).abs() < 0.001);
    }
}
