//! Chart-only data. Never submit a signal, mutate the study or query CMC implicitly.
use crate::{
    Study,
    chart::{GREEN, MUTED, RED},
};
use eframe::egui::{self, Align2, Color32, FontId, Painter, Rect, Stroke, Ui, pos2, vec2};
use qc_indicators::studies::{self, Line};
use qc_market_data::{Bar, History};
use qc_research::{Mark, Product, Runner, Specification, StrategyId};
use std::{
    ops::Range,
    sync::{
        Arc, Weak,
        mpsc::{self, Receiver, TryRecvError},
    },
};
#[derive(Default, Copy, Clone, PartialEq, Eq)]
struct Selection {
    upper: &'static str,
    lower: &'static str,
    smc: bool,
}
#[derive(Default)]
struct Data {
    upper: Vec<Line>,
    lower: Vec<Line>,
    marks: Vec<Mark>,
}
fn compute(h: &History, sel: Selection) -> Result<Data, &'static str> {
    let mut data = Data::default();
    if !sel.upper.is_empty() && sel.upper != "VPVR" {
        data.upper = studies::calculate(sel.upper, h.bars())?
    }
    if !sel.lower.is_empty() {
        data.lower = studies::calculate(sel.lower, h.bars())?
    }
    if sel.smc {
        let mut spec = Specification {
            id: StrategyId::SmcStructure,
            ..Default::default()
        };
        spec.model.product = Product::perpetual();
        let mut runner = Runner::for_interval(spec, h.market().interval_ms()?)?;
        for bar in h.bars() {
            runner.advance(bar, false)?;
            data.marks.extend_from_slice(runner.marks())
        }
    }
    Ok(data)
}
type Job<T> = Option<Receiver<Result<T, &'static str>>>;
fn task<T: Send + 'static>(
    ui: &Ui,
    f: impl FnOnce() -> Result<T, &'static str> + Send + 'static,
) -> Job<T> {
    let (tx, rx) = mpsc::channel();
    let ctx = ui.ctx().clone();
    std::thread::spawn(move || {
        let _ = tx.send(f());
        ctx.request_repaint();
    });
    Some(rx)
}
fn receive<T>(job: &mut Job<T>) -> Option<Result<T, &'static str>> {
    let result = match job.as_ref()?.try_recv() {
        Ok(v) => v,
        Err(TryRecvError::Empty) => return None,
        Err(TryRecvError::Disconnected) => Err("后台指标任务中断"),
    };
    *job = None;
    Some(result)
}
#[derive(Default)]
pub struct Layers {
    current: Selection,
    source: Weak<History>,
    data: Arc<Data>,
    job: Job<Data>,
    filter: [String; 2],
    cmc: Option<Arc<qc_feed::Sentiment>>,
    fetch: Job<qc_feed::Sentiment>,
    show_cmc: bool,
    error: Option<&'static str>,
}
fn picker(ui: &mut Ui, overlay: bool, selected: &mut &'static str, search: &mut String) {
    let label = if overlay { "主图" } else { "副图" };
    let value = if selected.is_empty() {
        "关闭"
    } else {
        *selected
    };
    egui::ComboBox::from_id_salt(label)
        .width(126.)
        .height(300.)
        .selected_text(format!("{label} · {value}"))
        .show_ui(ui, |ui| {
            ui.set_min_width(224.);
            ui.add(egui::TextEdit::singleline(search).hint_text("搜索中文名称或 ID"));
            let key = search.trim().to_lowercase();
            if ui.selectable_value(selected, "", "关闭").clicked() {
                search.clear()
            }
            for d in studies::catalogue().iter().filter(|d| d.overlay == overlay) {
                if !key.is_empty()
                    && !d.id.to_lowercase().contains(&key)
                    && !d.name.to_lowercase().contains(&key)
                    && !d.category.contains(&key)
                {
                    continue;
                }
                if ui
                    .selectable_value(selected, d.id.as_str(), format!("{}   {}", d.id, d.name))
                    .clicked()
                {
                    search.clear()
                }
            }
        });
}
impl Layers {
    pub fn snapshot(&self) -> Self {
        Self {
            current: self.current,
            source: if self.job.is_none() {
                self.source.clone()
            } else {
                Weak::new()
            },
            data: self.data.clone(),
            cmc: self.cmc.clone(),
            show_cmc: self.show_cmc,
            ..Default::default()
        }
    }
    pub fn controls(&mut self, ui: &mut Ui, study: &Study) {
        if let Some(result) = receive(&mut self.fetch) {
            match result {
                Ok(s) => {
                    self.cmc = Some(Arc::new(s));
                    self.show_cmc = true
                }
                Err(e) => self.error = Some(e),
            }
        }
        let mut sel = self.current;
        ui.horizontal_wrapped(|ui|{
 picker(ui,true,&mut sel.upper,&mut self.filter[0]);let previous=sel.lower;picker(ui,false,&mut sel.lower,&mut self.filter[1]);if sel.lower!=previous{self.show_cmc=false}
 if study.id!=StrategyId::SmcStructure{ui.checkbox(&mut sel.smc,"SMC 聪明钱").on_hover_text("双向默认结构，仅显示确认标注，不改变当前策略或成交。");}else{sel.smc=false}
 if self.fetch.is_some(){ui.spinner();ui.label("正在读取 CMC…");}else if ui.button(if self.cmc.is_none(){"加载 CMC 情绪"}else{"刷新 CMC"}).on_hover_text("联网读取 CoinMarketCap 恐惧与贪婪指数 · 不参与交易").clicked(){self.error=None;self.fetch=task(ui,||tokio::runtime::Builder::new_current_thread().enable_all().build().map_err(|_|"无法启动 CMC 网络任务")?.block_on(qc_feed::sentiment()));}
 if let Some(v)=&self.cmc{ui.checkbox(&mut self.show_cmc,format!("CMC {}/100",v.latest)).on_hover_text(format!("CoinMarketCap · 市场恐惧与贪婪指数\n更新 {} · {} 个日值\n仅显示历史观测，取消勾选恢复技术副图。",v.updated,v.daily.len()));}
 if self.job.is_some(){ui.spinner();}
 if matches!(sel.upper,"VPVR"|"AVP")||matches!(sel.lower,"CVD"|"VOL_DELTA"){ui.small("量价估算 · 非逐笔");}
 if matches!(sel.upper,"ZIGZAG"|"ICHIMOKU"|"PIVOT"){ui.small("含回绘 · 仅展示");}
 if let Some(e)=self.error{ui.colored_label(RED,e);}
 });
        if sel != self.current {
            self.current = sel;
            self.source = Weak::new();
        }
    }
    pub fn refresh(&mut self, ui: &Ui, h: &Arc<History>) {
        if !self.source.ptr_eq(&Arc::downgrade(h)) {
            self.source = Arc::downgrade(h);
            self.data = Arc::default();
            self.job = None;
            let sel = self.current;
            if sel != Selection::default() {
                let h = h.clone();
                self.job = task(ui, move || compute(&h, sel));
            }
        }
        if let Some(result) = receive(&mut self.job) {
            match result {
                Ok(data) => self.data = Arc::new(data),
                Err(e) => self.error = Some(e),
            }
        }
    }
    pub fn has_upper(&self) -> bool {
        !self.current.upper.is_empty()
    }
    pub fn marks(&self) -> &[Mark] {
        &self.data.marks
    }
    pub fn lower(&self) -> bool {
        self.show_cmc || !self.data.lower.is_empty()
    }
    pub fn scale(&self, range: Range<usize>, scale: &mut qc_charts::Scale) {
        for s in &self.data.upper {
            for &v in &s.values[range.clone()] {
                if v.is_finite() {
                    scale.min = scale.min.min(v);
                    scale.max = scale.max.max(v)
                }
            }
        }
    }
}

pub struct Frame<'a> {
    pub painter: &'a Painter,
    pub plot: Rect,
    pub scale: &'a qc_charts::Scale,
    pub height: f32,
    pub visible: &'a [Bar],
    pub start: usize,
    pub index: usize,
}
const PALETTE: [Color32; 5] = [
    Color32::from_rgb(80, 194, 255),
    Color32::from_rgb(248, 165, 85),
    Color32::from_rgb(198, 143, 255),
    GREEN,
    RED,
];
fn trace(p: &Painter, area: Rect, values: &[f64], bounds: (f64, f64), color: Color32, style: &str) {
    let step = area.width() / values.len() as f32;
    let p = p.with_clip_rect(area);
    let (min, max) = bounds;
    let y = |a: f64| area.bottom() - area.height() * ((a - min) / (max - min)) as f32;
    let mut path = Vec::new();
    let flush = |path: &mut Vec<egui::Pos2>| {
        if path.len() > 1 {
            p.add(egui::Shape::line(
                std::mem::take(path),
                Stroke::new(1.35, color),
            ));
        } else if let Some(x) = path.pop() {
            p.circle_filled(x, 1.7, color);
        }
    };
    for (i, &v) in values.iter().enumerate() {
        if !v.is_finite() {
            flush(&mut path);
            continue;
        }
        let x = area.left() + step * (i as f32 + 0.5);
        let pt = pos2(x, y(v));
        match style {
            "SAR" => {
                p.circle_filled(pt, 2., color);
            }
            "bar" => {
                let w = (step * 0.36).clamp(0.5, 14.);
                p.rect_filled(
                    Rect::from_two_pos(pos2(x - w, y(0.)), pos2(x + w, pt.y)),
                    0.,
                    if v >= 0. { GREEN } else { RED }.gamma_multiply(0.68),
                );
            }
            _ => path.push(pt),
        }
    }
    flush(&mut path);
}
fn legend(p: &Painter, area: Rect, lines: &[Line], index: usize) {
    let mut at = area.min;
    let p = p.with_clip_rect(area);
    for (k, s) in lines.iter().enumerate() {
        let v = s.values[index];
        let value = if v.is_finite() {
            format!("{v:.4}")
        } else {
            "—".into()
        };
        let rect = p.text(
            at,
            Align2::LEFT_TOP,
            format!("{} {value}", s.name),
            FontId::proportional(11.),
            PALETTE[k % 5],
        );
        at.x = rect.right() + 12.;
    }
}
impl Layers {
    pub fn paint(&self, f: Frame<'_>) {
        let Frame {
            painter: p,
            plot,
            scale,
            height,
            visible,
            start,
            index,
        } = f;
        let end = start + visible.len();
        let upper = Rect::from_min_size(plot.min, vec2(plot.width(), height));
        let header = Rect::from_min_size(plot.min - vec2(0., 19.), vec2(plot.width(), 18.));
        if self.current.upper == "VPVR" {
            let profile = studies::profile(visible);
            if profile.max > 0. {
                let y = |v| upper.top() + scale.y(v) * height;
                let right = plot.right();
                let unit = plot.width() * 0.23 / profile.max as f32;
                for bin in &profile.bins {
                    let left = right - unit * bin.total() as f32;
                    let mid = right - unit * bin.sell as f32;
                    let top = y(bin.high);
                    let bottom = y(bin.low).max(top + 1.);
                    for (a, z, color) in [(left, mid, GREEN), (mid, right, RED)] {
                        p.rect_filled(
                            Rect::from_min_max(pos2(a, top), pos2(z, bottom)),
                            0.,
                            color.gamma_multiply(0.44),
                        );
                    }
                }
                for (v, color) in [
                    (profile.val, MUTED),
                    (profile.vah, MUTED),
                    (profile.poc, PALETTE[1]),
                ] {
                    p.hline(upper.x_range(), y(v), Stroke::new(1., color));
                }
                p.text(
                    header.min,
                    Align2::LEFT_TOP,
                    format!(
                        "VPVR   POC {:.3}   VAH {:.3}   VAL {:.3}",
                        profile.poc, profile.vah, profile.val
                    ),
                    FontId::monospace(11.),
                    MUTED,
                );
            }
        } else {
            for (k, line) in self.data.upper.iter().enumerate() {
                trace(
                    p,
                    upper,
                    &line.values[start..end],
                    (scale.min, scale.max),
                    PALETTE[k % 5],
                    self.current.upper,
                )
            }
            legend(p, header, &self.data.upper, index);
        }
        if !self.lower() {
            return;
        }
        let top = upper.bottom() + 5.;
        p.hline(
            plot.x_range(),
            top,
            Stroke::new(1., MUTED.gamma_multiply(0.4)),
        );
        let area = Rect::from_min_max(
            pos2(plot.left(), (top + 17.).min(plot.bottom() - 4.)),
            plot.max,
        );
        let title = Rect::from_min_size(pos2(plot.left(), top + 1.), vec2(plot.width(), 16.));
        let bounds = if let Some(s) = self.cmc.as_ref().filter(|_| self.show_cmc) {
            let values: Vec<_> = visible
                .iter()
                .map(|a| s.at(a.open_ms).map_or(f64::NAN, f64::from))
                .collect();
            let v = values[index - start];
            let label = if v.is_finite() {
                format!("{v:.0}/100")
            } else {
                "此时无历史观测".into()
            };
            p.text(
                title.min,
                Align2::LEFT_TOP,
                format!("CoinMarketCap · 恐惧与贪婪   {label}"),
                FontId::proportional(11.),
                MUTED,
            );
            trace(p, area, &values, (0., 100.), PALETTE[1], "CMC");
            (0., 100.)
        } else {
            let lines = &self.data.lower;
            legend(p, title, lines, index);
            let (mut min, mut max) = (f64::INFINITY, f64::NEG_INFINITY);
            for s in lines {
                for &x in &s.values[start..end] {
                    if x.is_finite() {
                        min = min.min(x);
                        max = max.max(x)
                    }
                }
            }
            if !min.is_finite() {
                return;
            }
            if lines.iter().any(|s| s.histogram) {
                min = min.min(0.);
                max = max.max(0.)
            }
            let pad = ((max - min) * 0.07).max(max.abs() * 1e-6).max(1e-10);
            let bounds = (min - pad, max + pad);
            for (k, s) in lines.iter().enumerate() {
                trace(
                    p,
                    area,
                    &s.values[start..end],
                    bounds,
                    PALETTE[k % 5],
                    if s.histogram { "bar" } else { "line" },
                )
            }
            bounds
        };
        if area.height() > 22. {
            for (y, v, align) in [
                (area.top(), bounds.1, Align2::LEFT_TOP),
                (area.bottom(), bounds.0, Align2::LEFT_BOTTOM),
            ] {
                p.text(
                    pos2(area.right() + 8., y),
                    align,
                    format!("{v:.3}"),
                    FontId::monospace(11.),
                    MUTED,
                );
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use qc_market_data::Market;
    #[test]
    fn independent_layers_render_share_and_invalidate_without_changing_trades() {
        let bars = (0..260)
            .map(|i| {
                let x = 100. + (i as f64 * 0.23).sin() * 7.;
                Bar {
                    open_ms: i * 60_000,
                    open: x,
                    high: x + 2.,
                    low: x - 2.,
                    close: x + 1.,
                    volume: 25.,
                }
            })
            .collect();
        let h = Arc::new(
            History::completed(
                Market {
                    source: "test".into(),
                    symbol: "A/B".into(),
                    timeframe: "1m".into(),
                },
                bars,
                i64::MAX,
            )
            .unwrap(),
        );
        let study = Study::run(h.clone(), Default::default(), None).unwrap();
        let before = study.replay.fills.clone();
        let sel = Selection {
            upper: "BOLL",
            lower: "MACD",
            smc: true,
        };
        let mut chart = crate::chart::Chart::new(h.bars().len());
        chart.layers = Layers {
            current: sel,
            source: Arc::downgrade(&h),
            data: Arc::new(compute(&h, sel).unwrap()),
            ..Default::default()
        };
        assert!(!chart.layers.marks().is_empty());
        let pinned = chart.layers.snapshot();
        assert!(Arc::ptr_eq(&pinned.data, &chart.layers.data));
        let ctx = egui::Context::default();
        for cmc in [false, true] {
            if cmc {
                chart.layers.cmc = Some(Arc::new(qc_feed::Sentiment {
                    latest: 91,
                    updated: "fixture".into(),
                    daily: vec![(0, 24)],
                }));
                chart.layers.show_cmc = true;
                chart.layers.current.upper = "VPVR";
            }
            let output = ctx.run(
                egui::RawInput {
                    screen_rect: Some(Rect::from_min_size(egui::Pos2::ZERO, vec2(900., 520.))),
                    ..Default::default()
                },
                |ctx| {
                    egui::CentralPanel::default().show(ctx, |ui| {
                        chart.layers.controls(ui, &study);
                        chart.draw(ui, &study, &mut crate::drawings::Book::default(), None);
                    });
                },
            );
            assert!(output.shapes.len() > 300);
        }
        assert_eq!(study.replay.fills, before);
        chart.layers.current = Selection::default();
        let next = Arc::new(
            History::completed(h.market().clone(), h.bars()[..60].to_vec(), i64::MAX).unwrap(),
        );
        let _ = ctx.run(Default::default(), |ctx| {
            egui::CentralPanel::default().show(ctx, |ui| chart.layers.refresh(ui, &next));
        });
        assert!(chart.layers.marks().is_empty());
        assert!(!pinned.marks().is_empty());
    }
}
