use crate::Study;
use chrono::DateTime;
use eframe::egui::{self, Align2, Color32, FontId, Rect, Sense, Stroke, Ui, pos2, vec2};
use qc_charts::{Scale, Viewport};
use qc_research::Side;

pub const GREEN: Color32 = Color32::from_rgb(37, 211, 165);
pub const RED: Color32 = Color32::from_rgb(252, 104, 125);
pub const MUTED: Color32 = Color32::from_rgb(146, 167, 192);
const GRID: Color32 = Color32::from_rgb(32, 47, 64);
const FAST: Color32 = Color32::from_rgb(250, 191, 90);
const SLOW: Color32 = Color32::from_rgb(138, 157, 255);

fn date(ms: i64, format: &str) -> String {
    DateTime::from_timestamp_millis(ms)
        .map(|dt| dt.format(format).to_string())
        .unwrap_or_default()
}

pub fn price(p: f64) -> String {
    let digits = if p >= 100. {
        2
    } else if p >= 1. {
        4
    } else {
        8
    };
    format!("{p:.digits$}")
}

pub struct Chart {
    pub view: Viewport,
    pub averages: bool,
    pub markers: bool,
    pub events: bool,
    pub layers: crate::layers::Layers,
    drag: f32,
    pub cursor: Option<i64>,
}

impl Chart {
    pub fn new(count: usize) -> Self {
        Self {
            view: Viewport::latest(count),
            averages: true,
            markers: true,
            events: true,
            layers: Default::default(),
            drag: 0.,
            cursor: None,
        }
    }
    pub fn draw(
        &mut self,
        ui: &mut Ui,
        study: &Study,
        book: &mut crate::drawings::Book,
        linked: Option<i64>,
    ) {
        self.cursor = None;
        self.layers.refresh(ui, &study.history);
        let bars = study.history.bars();
        let replay = &study.replay;
        let (outer, response) =
            ui.allocate_exact_size(ui.available_size(), Sense::click_and_drag());
        if outer.width() < 210. || outer.height() < 160. {
            return;
        }
        let header = if self.layers.has_upper() { 67. } else { 48. };
        let plot = Rect::from_min_max(outer.min + vec2(4., header), outer.max - vec2(93., 30.));
        let pointer = response.hover_pos().filter(|p| plot.contains(*p));
        let fraction = |x: f32| ((x - plot.left()) / plot.width()).clamp(0., 1.);
        if response.double_clicked() {
            self.view = Viewport::latest(bars.len());
        }
        if let Some(p) = pointer {
            let scroll = ui.input(|i| i.raw_scroll_delta.y);
            if scroll != 0. {
                self.view
                    .zoom((-scroll * 0.006).exp().clamp(0.5, 2.), fraction(p.x));
            }
            ui.ctx().set_cursor_icon(egui::CursorIcon::Crosshair);
        }
        if response.drag_started() {
            self.drag = 0.;
        }
        self.drag -= response.drag_delta().x * self.view.range().len() as f32 / plot.width();
        self.view.pan(self.drag.trunc() as isize);
        self.drag = self.drag.fract();
        let range = self.view.range();
        let visible = &bars[range.clone()];
        let Some(mut scale) = Scale::visible(visible) else {
            return;
        };
        let step = plot.width() / visible.len() as f32;
        let x = |i: usize| plot.left() + (i as f32 + 0.5) * step;
        self.layers.scale(range.clone(), &mut scale);
        let height = if self.layers.lower() {
            (plot.height() * 0.69).min(plot.height() - 40.).max(12.)
        } else {
            plot.height() * 0.81
        };
        let y = |value: f64| plot.top() + scale.y(value) * height;
        let p = ui.painter_at(outer);
        let line = Stroke::new(1., GRID);
        let font = FontId::monospace(11.);
        for i in 0..=5 {
            let ratio = i as f64 / 5.;
            let value = scale.max - (scale.max - scale.min) * ratio;
            p.hline(plot.x_range(), y(value), line);
            p.text(
                pos2(plot.right() + 9., y(value)),
                Align2::LEFT_CENTER,
                price(value),
                font.clone(),
                MUTED,
            );
        }
        let ticks = (plot.width() / 120.).max(1.) as usize;
        let format = if visible.last().unwrap().open_ms - visible[0].open_ms > 86_400_000 * 4 {
            "%y-%m-%d"
        } else {
            "%m-%d %H:%M"
        };
        for i in 0..ticks.min(visible.len()) {
            let k = (i * 2 + 1) * visible.len() / (ticks.min(visible.len()) * 2);
            p.vline(x(k), plot.y_range(), line);
            p.text(
                pos2(x(k), plot.bottom() + 15.),
                Align2::CENTER_CENTER,
                date(visible[k].open_ms, format),
                font.clone(),
                MUTED,
            );
        }
        let width = (step * 0.69).clamp(1., 28.);
        let candles = p.with_clip_rect(plot);
        for (i, b) in visible.iter().enumerate() {
            let color = if b.close >= b.open { GREEN } else { RED };
            candles.vline(x(i), y(b.high)..=y(b.low), Stroke::new(1., color));
            candles.rect_filled(
                Rect::from_center_size(
                    pos2(x(i), (y(b.open) + y(b.close)) / 2.),
                    vec2(width, (y(b.open) - y(b.close)).abs().max(1.)),
                ),
                0.,
                color,
            );
            if self.layers.lower() {
                continue;
            }
            let volume =
                (b.volume / scale.volume.max(f64::MIN_POSITIVE)) as f32 * plot.height() * 0.16;
            candles.rect_filled(
                Rect::from_center_size(
                    pos2(x(i), plot.bottom() - volume / 2.),
                    vec2(width, volume),
                ),
                0.,
                color.gamma_multiply(0.48),
            );
        }
        if self.averages && study.python.is_none() {
            let overlay =
                p.with_clip_rect(Rect::from_min_size(plot.min, vec2(plot.width(), height)));
            for (values, color) in [(&replay.fast, FAST), (&replay.slow, SLOW)] {
                let points: Vec<_> = values[range.clone()]
                    .iter()
                    .enumerate()
                    .filter(|(_, v)| v.is_finite())
                    .map(|(k, v)| pos2(x(k), y(*v)))
                    .collect();
                if points.len() > 1 {
                    overlay.add(egui::Shape::line(points, Stroke::new(1.35, color)));
                }
            }
        }
        let strategy_marks = if self.events {
            replay.marks.as_slice()
        } else {
            &[]
        };
        for marks in [strategy_marks, self.layers.marks()] {
            let first = marks.partition_point(|m| m.index < range.start);
            let mut labels = Vec::<Rect>::new();
            for mark in marks[first..].iter().take_while(|m| m.index < range.end) {
                let color = if mark.up { GREEN } else { RED };
                let px = x(mark.index - range.start);
                let py = y(mark.price);
                if let Some(end) = mark.end {
                    let rect =
                        Rect::from_two_pos(pos2(px, py), pos2(px + (step * 5.).max(8.), y(end)));
                    candles.rect_filled(rect, 0., color.gamma_multiply(0.16));
                    candles.hline(rect.x_range(), py, Stroke::new(1., color));
                } else {
                    candles.circle_filled(pos2(px, py), 2.2, color);
                }
                if step < 3. || py < plot.top() || py > plot.bottom() {
                    continue;
                }
                let label = mark.kind.label(mark.up);
                let pos = pos2(px, py + if mark.up { -10. } else { 10. });
                let rect =
                    Rect::from_center_size(pos, vec2(9. * label.chars().count() as f32 + 6., 15.));
                if labels.iter().rev().take(20).any(|r| r.intersects(rect)) {
                    continue;
                }
                labels.push(rect);
                candles.rect_filled(rect, 2., Color32::from_black_alpha(170));
                candles.text(
                    pos,
                    Align2::CENTER_CENTER,
                    label,
                    FontId::proportional(11.),
                    color,
                );
            }
        }
        if self.markers {
            let start = replay.fills.partition_point(|f| f.index < range.start);
            for f in replay.fills[start..]
                .iter()
                .take_while(|f| f.index < range.end)
            {
                let (text, level, color) = match f.side {
                    Side::Buy => ("B", y(bars[f.index].low) + 10., GREEN),
                    Side::Sell => ("S", y(bars[f.index].high) - 10., RED),
                };
                candles.text(
                    pos2(x(f.index - range.start), level),
                    Align2::CENTER_CENTER,
                    text,
                    FontId::monospace(13.),
                    color,
                );
            }
        }
        book.paint(
            &response,
            Rect::from_min_size(plot.min, vec2(plot.width(), height)),
            &scale,
            study.history.market(),
            visible,
        );
        let linked_index = linked.and_then(|stamp| {
            let k = visible
                .partition_point(|b| b.open_ms <= stamp)
                .checked_sub(1)?;
            (stamp - visible[k].open_ms < study.history.market().interval_ms().ok()?)
                .then_some(k + range.start)
        });
        let index = pointer
            .and_then(|pos| self.view.at(fraction(pos.x)))
            .or(linked_index)
            .unwrap_or(range.end - 1);
        self.layers.paint(crate::layers::Frame {
            painter: &p,
            plot,
            scale: &scale,
            height,
            visible,
            start: range.start,
            index,
        });
        let b = &bars[index];
        if pointer.is_some() {
            self.cursor = Some(b.open_ms);
        } else if linked_index.is_some() {
            p.vline(
                x(index - range.start),
                plot.y_range(),
                Stroke::new(1., MUTED),
            );
        }
        if let Some(pos) = pointer {
            p.vline(
                x(index - range.start),
                plot.y_range(),
                Stroke::new(1., MUTED),
            );
            if pos.y <= plot.top() + height {
                p.hline(plot.x_range(), pos.y, Stroke::new(1., MUTED));
                let v =
                    scale.max - f64::from((pos.y - plot.top()) / height) * (scale.max - scale.min);
                p.rect_filled(
                    Rect::from_min_size(pos2(plot.right(), pos.y - 10.), vec2(93., 20.)),
                    3.,
                    MUTED,
                );
                p.text(
                    pos2(plot.right() + 6., pos.y),
                    Align2::LEFT_CENTER,
                    price(v),
                    font,
                    Color32::BLACK,
                );
            }
        }
        let label = if plot.width() < 610. {
            format!(
                "{}  C {}  Vol {:.2}",
                date(b.open_ms, "%m-%d %H:%M"),
                price(b.close),
                b.volume
            )
        } else {
            format!(
                "{} UTC   O {}   H {}   L {}   C {}   Vol {:.2}",
                date(b.open_ms, "%Y-%m-%d %H:%M"),
                price(b.open),
                price(b.high),
                price(b.low),
                price(b.close),
                b.volume
            )
        };
        p.text(
            outer.min,
            Align2::LEFT_TOP,
            label,
            FontId::monospace(12.),
            MUTED,
        );
        if self.averages && study.python.is_none() {
            for (period, v, offset, color) in [
                (study.settings.fast, replay.fast[index], 0., FAST),
                (study.settings.slow, replay.slow[index], 168., SLOW),
            ] {
                let value = if v.is_finite() { price(v) } else { "--".into() };
                p.text(
                    outer.min + vec2(offset, 21.),
                    Align2::LEFT_TOP,
                    if !matches!(
                        study.id,
                        crate::StrategyId::SmaCross | crate::StrategyId::EmaCross
                    ) {
                        let (a, b) = match study.id {
                            crate::StrategyId::SmcStructure => ("Swing H", "Swing L"),
                            crate::StrategyId::IchimokuCloud => ("云顶", "云底"),
                            crate::StrategyId::ChannelBreakout
                            | crate::StrategyId::PaperTradingRangeBreakout
                            | crate::StrategyId::ObvRsiBreakout
                            | crate::StrategyId::BbKeltnerSqueeze => ("HIGH", "LOW"),
                            _ => ("A", "B"),
                        };
                        format!("{}  {value}", if offset == 0. { a } else { b })
                    } else {
                        format!("{} {period}  {value}", study.model.average.name())
                    },
                    FontId::monospace(12.),
                    color,
                );
            }
        }
    }
}
