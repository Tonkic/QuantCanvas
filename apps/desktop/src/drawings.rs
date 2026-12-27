use eframe::egui::{self, Color32, Rect, Stroke, Ui, pos2};
use qc_charts::Scale;
use qc_market_data::{Bar, Market};
use serde::{Deserialize, Serialize};
use std::{fs, path::PathBuf};

#[derive(Default, Debug, PartialEq, Clone, Copy, Serialize, Deserialize)]
enum Tool {
    #[default]
    Cursor,
    Level,
    Trend,
    Box,
    Fib,
}
#[derive(Clone, Copy, Serialize, Deserialize)]
struct Anchor {
    time: i64,
    price: f64,
}
#[derive(Clone, Copy, Serialize, Deserialize)]
struct Drawing {
    tool: Tool,
    a: Anchor,
    b: Anchor,
}
#[derive(Default, Serialize, Deserialize)]
struct Layer {
    marks: Vec<Drawing>,
    #[serde(skip)]
    redo: Vec<Drawing>,
}
impl Layer {
    fn undo(&mut self) -> bool {
        let Some(d) = self.marks.pop() else {
            return false;
        };
        self.redo.push(d);
        true
    }
    fn redo(&mut self) -> bool {
        let Some(d) = self.redo.pop() else {
            return false;
        };
        self.marks.push(d);
        true
    }
}
#[derive(Default)]
pub struct Book {
    layers: Vec<(Market, Layer)>,
    tool: Tool,
    first: Option<(Market, Anchor)>,
    editing: Option<Market>,
    error: Option<String>,
}
fn path() -> PathBuf {
    std::env::var_os("QUANTCANVAS_DATA_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into())
        .join("desktop-drawings-v1.json")
}
impl Book {
    pub fn load() -> Self {
        match fs::read(path()) {
            Ok(raw) => match serde_json::from_slice(&raw) {
                Ok(layers) => Self {
                    layers,
                    ..Self::default()
                },
                Err(_) => Self {
                    error: Some("绘图文件格式错误，已禁止覆盖".into()),
                    ..Self::default()
                },
            },
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => Self::default(),
            Err(err) => Self {
                error: Some(err.to_string()),
                ..Self::default()
            },
        }
    }
    fn layer(&mut self, key: &Market) -> &mut Layer {
        let i = self
            .layers
            .iter()
            .position(|(k, _)| k == key)
            .unwrap_or_else(|| {
                self.layers.push((key.clone(), Layer::default()));
                self.layers.len() - 1
            });
        &mut self.layers[i].1
    }
    fn save(&mut self) {
        if self.error.is_some() {
            return;
        }
        let target = path();
        let temp = target.with_extension(format!("{}.tmp", std::process::id()));
        let result = (|| -> std::io::Result<()> {
            fs::create_dir_all(target.parent().unwrap())?;
            fs::write(&temp, serde_json::to_vec(&self.layers)?)?;
            fs::rename(&temp, target)
        })();
        if let Err(e) = result {
            self.error = Some(format!("绘图未保存：{e}"));
        }
    }
    pub fn tools(&mut self, ui: &mut Ui, m: &Market) {
        for (tool, label) in [
            (Tool::Cursor, "光标"),
            (Tool::Level, "水平"),
            (Tool::Trend, "趋势"),
            (Tool::Box, "矩形"),
            (Tool::Fib, "回撤"),
        ] {
            if ui.selectable_value(&mut self.tool, tool, label).clicked() {
                self.first = None;
            }
        }
        let editing = self.editing.clone().unwrap_or_else(|| m.clone());
        if ui
            .button("撤销")
            .on_hover_text(format!("{} {}", editing.symbol, editing.timeframe))
            .clicked()
            && self.first.take().is_none()
            && self.layer(&editing).undo()
        {
            self.save();
        }
        if ui.button("重做").clicked() && self.layer(&editing).redo() {
            self.save();
        }
        if self.first.is_some() {
            ui.small("选择终点 · 右键取消");
        }
        if let Some(e) = &self.error {
            ui.colored_label(Color32::LIGHT_RED, e);
        }
    }
    pub fn paint(
        &mut self,
        response: &egui::Response,
        rect: Rect,
        scale: &Scale,
        m: &Market,
        bars: &[Bar],
    ) {
        if response.clicked() {
            self.editing = Some(m.clone());
        }
        if response.secondary_clicked() {
            self.first = None;
            self.tool = Tool::Cursor;
        }
        let step = rect.width() / bars.len() as f32;
        let cursor = response.hover_pos().filter(|p| rect.contains(*p)).map(|p| {
            let idx = (((p.x - rect.left()) / step) as usize).min(bars.len() - 1);
            Anchor {
                time: bars[idx].open_ms,
                price: scale.max
                    - (scale.max - scale.min) * f64::from((p.y - rect.top()) / rect.height()),
            }
        });
        let first = self.first.as_ref().filter(|(k, _)| k == m).map(|v| v.1);
        let mut preview = first.zip(cursor).map(|(a, b)| Drawing {
            tool: self.tool,
            a,
            b,
        });
        if self.tool != Tool::Cursor
            && response.clicked()
            && let Some(b) = cursor
        {
            if self.tool == Tool::Level || first.is_some() {
                let d = Drawing {
                    tool: self.tool,
                    a: first.unwrap_or(b),
                    b,
                };
                let layer = self.layer(m);
                layer.marks.push(d);
                layer.redo.clear();
                self.first = None;
                preview = None;
                self.save();
            } else {
                self.first = Some((m.clone(), b));
            }
            response.ctx.request_repaint();
        }
        let duration = m.interval_ms().unwrap_or(1) as f64;
        let p = egui::Painter::new(response.ctx.clone(), response.layer_id, rect);
        let l = self.layer(m);
        let project = |a: Anchor| {
            let offset = if a.time < bars[0].open_ms {
                a.time.saturating_sub(bars[0].open_ms) as f64 / duration
            } else if a.time > bars.last().unwrap().open_ms {
                bars.len() as f64 - 1. + (a.time - bars.last().unwrap().open_ms) as f64 / duration
            } else {
                bars.partition_point(|bar| bar.open_ms < a.time) as f64
            };
            pos2(
                rect.left() + (offset as f32 + 0.5) * step,
                rect.top() + scale.y(a.price) * rect.height(),
            )
        };
        let stroke = Stroke::new(1.35, Color32::from_rgb(94, 192, 248));
        for d in l.marks.iter().chain(preview.iter()) {
            let (a, b) = (project(d.a), project(d.b));
            match d.tool {
                Tool::Level => {
                    p.hline(rect.x_range(), a.y, stroke);
                }
                Tool::Trend => {
                    p.line_segment([a, b], stroke);
                }
                Tool::Box => {
                    p.rect_stroke(
                        Rect::from_two_pos(a, b),
                        0.,
                        stroke,
                        egui::StrokeKind::Inside,
                    );
                }
                Tool::Fib => {
                    for ratio in [0., 0.236, 0.382, 0.5, 0.618, 0.786, 1.] {
                        let y = a.y + (b.y - a.y) * ratio;
                        p.hline(a.x.min(b.x)..=a.x.max(b.x), y, stroke);
                        p.text(
                            pos2(a.x.min(b.x), y),
                            egui::Align2::LEFT_BOTTOM,
                            format!("{:.1}%", ratio * 100.),
                            egui::FontId::monospace(10.),
                            stroke.color,
                        );
                    }
                }
                Tool::Cursor => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn drawings_follow_market_identity_and_undo_is_local() {
        let a = Market {
            source: "kraken".into(),
            symbol: "A-B/C".into(),
            timeframe: "1m".into(),
        };
        let b = Market {
            symbol: "A/B-C".into(),
            ..a.clone()
        };
        let mut book = Book::default();
        let anchor = Anchor {
            time: 120000,
            price: 25.,
        };
        book.layer(&a).marks.push(Drawing {
            tool: Tool::Trend,
            a: anchor,
            b: anchor,
        });
        assert!(!book.layer(&b).undo());
        assert!(book.layer(&a).undo());
        assert!(book.layer(&a).redo());
        let mut restored = Book {
            layers: serde_json::from_slice(&serde_json::to_vec(&book.layers).unwrap()).unwrap(),
            ..Default::default()
        };
        assert_eq!(restored.layer(&a).marks[0].a.time, 120000);
        assert!(restored.layer(&b).marks.is_empty());
    }
}
