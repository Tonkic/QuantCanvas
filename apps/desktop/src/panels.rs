use crate::{Study, chart::Chart, drawings::Book};
use eframe::egui::{self, Ui};
use std::sync::Arc;

struct Pin {
    study: Arc<Study>,
    chart: Chart,
    detached: bool,
    id: usize,
}
pub struct Panels {
    pins: Vec<Pin>,
    book: Book,
    linked: bool,
    cursor: Option<i64>,
    serial: usize,
}
impl Panels {
    pub fn new() -> Self {
        Self {
            pins: Vec::new(),
            book: Book::load(),
            linked: true,
            cursor: None,
            serial: 0,
        }
    }
    fn pin(&mut self, study: &Arc<Study>, detached: bool) {
        self.serial += 1;
        let mut chart = Chart::new(study.history.bars().len());
        chart.view.zoom(2., 1.);
        self.pins.push(Pin {
            study: study.clone(),
            chart,
            detached,
            id: self.serial,
        });
    }
    pub fn show(&mut self, ui: &mut Ui, study: &Arc<Study>, main: &mut Chart) {
        ui.horizontal_wrapped(|ui| {
            if ui
                .add_enabled(self.pins.len() < 3, egui::Button::new("固定副图"))
                .clicked()
            {
                self.pin(study, false);
                self.pins.last_mut().unwrap().chart.layers = main.layers.snapshot();
            }
            if ui
                .add_enabled(self.pins.len() < 3, egui::Button::new("独立窗口"))
                .clicked()
            {
                self.pin(study, true);
                self.pins.last_mut().unwrap().chart.layers = main.layers.snapshot();
            }
            ui.checkbox(&mut self.linked, "时间联动");
            ui.separator();
            self.book.tools(ui, study.history.market());
        });
        let prior = self.linked.then_some(self.cursor).flatten();
        let mut hovered = None;
        let mut remove = None;
        let mut detach = None;
        let n = 1 + self.pins.iter().filter(|p| !p.detached).count();
        let rows = if n > 2 { 2 } else { 1 };
        let h = ((ui.available_height() - 8. * (rows - 1) as f32) / rows as f32).max(198.);
        let mut visible = self.pins.iter_mut().filter(|p| !p.detached);
        ui.scope(|ui| {
            for row in 0..rows {
                ui.columns((n - row * 2).min(2), |cols| {
                    for (col, ui) in cols.iter_mut().enumerate() {
                        let (s, chart, id) = if row == 0 && col == 0 {
                            (study.as_ref(), &mut *main, 0)
                        } else {
                            let pin = visible.next().unwrap();
                            (pin.study.as_ref(), &mut pin.chart, pin.id)
                        };
                        ui.push_id(("pane", id), |ui| {
                            ui.set_height(h);
                            if n > 1 {
                                ui.horizontal(|ui| {
                                    let m = s.history.market();
                                    ui.strong(format!(
                                        "{} · {} · {}",
                                        m.symbol,
                                        m.timeframe,
                                        s.title()
                                    ));
                                    if id != 0 {
                                        if ui.small_button("弹出").clicked() {
                                            detach = Some(id);
                                        }
                                        if ui.small_button("关闭").clicked() {
                                            remove = Some(id);
                                        }
                                    } else {
                                        ui.small("主图");
                                    }
                                });
                            }
                            chart.draw(ui, s, &mut self.book, prior);
                            hovered = chart.cursor.or(hovered);
                        });
                    }
                });
            }
        });
        for pin in self.pins.iter_mut().filter(|p| p.detached) {
            let m = pin.study.history.market();
            let title = format!(
                "{} · {} · {} | QuantCanvas",
                m.source, m.symbol, m.timeframe
            );
            let id = egui::ViewportId::from_hash_of(("pin", pin.id));
            ui.ctx().show_viewport_immediate(
                id,
                egui::ViewportBuilder::default()
                    .with_title(title)
                    .with_inner_size([940., 570.]),
                |ctx, _| {
                    if ctx.input(|i| i.viewport().close_requested()) {
                        remove = Some(pin.id);
                    }
                    egui::CentralPanel::default().show(ctx, |ui| {
                        ui.horizontal_wrapped(|ui| self.book.tools(ui, m));
                        pin.chart.draw(ui, &pin.study, &mut self.book, prior);
                        hovered = pin.chart.cursor.or(hovered);
                    });
                },
            );
        }
        if let Some(id) = detach
            && let Some(pin) = self.pins.iter_mut().find(|p| p.id == id)
        {
            pin.detached = true;
        }
        self.pins.retain(|p| Some(p.id) != remove);
        if hovered != self.cursor || detach.is_some() || remove.is_some() {
            self.cursor = hovered;
            ui.ctx().request_repaint();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use qc_market_data::{Bar, History, Market};
    #[test]
    fn four_panes_share_data_and_scroll_independently() {
        let history = History::completed(
            Market {
                source: "test".into(),
                symbol: "A/B".into(),
                timeframe: "1m".into(),
            },
            (0..500)
                .map(|i| Bar {
                    open_ms: i * 60000,
                    open: 100.,
                    high: 102.,
                    low: 99.,
                    close: 101.,
                    volume: 1.,
                })
                .collect(),
            i64::MAX,
        )
        .unwrap();
        let study = Arc::new(
            Study::run(Arc::new(history), Default::default(), Default::default()).unwrap(),
        );
        let mut panes = Panels {
            pins: vec![],
            book: Book::default(),
            linked: true,
            cursor: None,
            serial: 0,
        };
        for _ in 0..3 {
            panes.pin(&study, false);
        }
        let mut main = Chart::new(500);
        main.view.pan(-40);
        let ctx = egui::Context::default();
        let input = egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(1280., 800.),
            )),
            ..Default::default()
        };
        let output = ctx.run(input, |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| panes.show(ui, &study, &mut main));
        });
        assert!(output.shapes.len() > 500);
        assert_eq!(Arc::strong_count(&study), 4);
        assert_eq!(main.view.range().end, 460);
        assert!(panes.pins.iter().all(|p| p.chart.view.range().end == 500));
        panes.pins[0].detached = true;
        let child = egui::ViewportId::from_hash_of(("pin", panes.pins[0].id));
        ctx.set_embed_viewports(false);
        egui::Context::set_immediate_viewport_renderer(move |_, mut viewport| {
            assert_eq!(viewport.ids.this, child);
            let ctx = egui::Context::default();
            let mut input = egui::RawInput {
                viewport_id: child,
                ..Default::default()
            };
            input
                .viewports
                .entry(child)
                .or_default()
                .events
                .push(egui::ViewportEvent::Close);
            let _ = ctx.run(input, |ctx| (viewport.viewport_ui_cb)(ctx));
        });
        let _ = ctx.run(egui::RawInput::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| panes.show(ui, &study, &mut main));
        });
        assert_eq!(panes.pins.len(), 2);
        assert_eq!(Arc::strong_count(&study), 3);
    }
}
