use crate::{
    Study,
    chart::{Chart, GREEN, MUTED, RED, price},
    discover, history_root,
};
use eframe::egui::{self, Color32, Context, RichText, Ui};
use qc_charts::Viewport;
use qc_research::Side;
use qc_research::{Average, Product, Reason, Sizing, Specification, StrategyId};
use std::{
    path::PathBuf,
    sync::mpsc::{self, Receiver, TryRecvError},
};

pub struct Workspace {
    trace_frames: bool,
    files: Vec<PathBuf>,
    selected: Option<PathBuf>,
    study: Option<std::sync::Arc<Study>>,
    panels: crate::panels::Panels,
    live: crate::live::Live,
    pending: Option<Receiver<Result<Study, String>>>,
    saving: Option<Receiver<Result<usize, String>>>,
    saved: String,
    spec: Specification,
    filter: String,
    python: Option<String>,
    #[cfg(feature = "legacy-python")]
    legacy: Vec<crate::bridge::Legacy>,
    #[cfg(feature = "legacy-python")]
    directory: Option<Receiver<Result<Vec<crate::bridge::Legacy>, String>>>,
    chart: Chart,
    error: String,
}

fn style(ctx: &Context) {
    let mut fonts = egui::FontDefinitions::default();
    let candidates = [
        "C:/Windows/Fonts/msyhl.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ];
    if let Some(bytes) = candidates.iter().find_map(|path| std::fs::read(path).ok()) {
        fonts
            .font_data
            .insert("cjk".into(), egui::FontData::from_owned(bytes).into());
        for family in fonts.families.values_mut() {
            family.push("cjk".into());
        }
        ctx.set_fonts(fonts);
    }
    let mut theme = egui::Visuals::dark();
    theme.panel_fill = Color32::from_rgb(14, 23, 35);
    theme.window_fill = theme.panel_fill;
    theme.faint_bg_color = Color32::from_rgb(22, 36, 51);
    theme.widgets.inactive.bg_fill = Color32::from_rgb(30, 47, 67);
    theme.selection.bg_fill = Color32::from_rgb(18, 80, 84);
    theme.override_text_color = Some(Color32::from_rgb(220, 232, 245));
    ctx.set_visuals(theme);
    ctx.style_mut(|s| {
        s.spacing.item_spacing = egui::vec2(10., 8.);
        s.spacing.button_padding = egui::vec2(9., 5.);
    });
}

impl Workspace {
    pub fn new(ctx: &Context, initial: Option<PathBuf>) -> Self {
        style(ctx);
        let files = discover(&history_root());
        let selected = initial.or_else(|| files.first().cloned());
        let mut this = Self {
            trace_frames: std::env::var_os("QUANTCANVAS_TRACE_FRAMES").is_some(),
            files,
            selected: None,
            study: None,
            pending: None,
            saving: None,
            saved: String::new(),
            spec: Specification::default(),
            filter: String::new(),
            python: None,
            #[cfg(feature = "legacy-python")]
            legacy: Vec::new(),
            #[cfg(feature = "legacy-python")]
            directory: None,
            chart: Chart::new(0),
            panels: crate::panels::Panels::new(),
            live: Default::default(),
            error: String::new(),
        };
        if let Some(file) = selected {
            this.load(ctx, file);
        }
        this
    }
    fn start(
        &mut self,
        ctx: &Context,
        work: impl FnOnce() -> Result<Study, String> + Send + 'static,
    ) {
        let (tx, rx) = mpsc::channel();
        self.pending = Some(rx);
        self.error.clear();
        let ctx = ctx.clone();
        std::thread::spawn(move || {
            let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(work))
                .unwrap_or_else(|_| Err("读取或计算失败".into()));
            let _ = tx.send(result);
            ctx.request_repaint();
        });
    }
    fn load(&mut self, ctx: &Context, path: PathBuf) {
        self.live.stop();
        self.selected = Some(path.clone());
        self.study = None;
        let spec = self.spec;
        let python = self.python.clone();
        self.start(ctx, move || Study::open(&path, spec, python));
    }
    fn receive(&mut self) {
        if let Some(rx) = &self.saving {
            match rx.try_recv() {
                Ok(Ok(count)) => {
                    self.files = discover(&history_root());
                    self.saved = format!("保存完成，新增 {count} 根");
                    self.saving = None;
                }
                Ok(Err(e)) => {
                    self.error = e;
                    self.saving = None;
                }
                Err(TryRecvError::Disconnected) => {
                    self.error = "保存线程意外退出".into();
                    self.saving = None;
                }
                Err(TryRecvError::Empty) => {}
            }
        }
        let Some(rx) = &self.pending else {
            return;
        };
        match rx.try_recv() {
            Ok(Ok(study)) => {
                if self.study.as_ref().is_none_or(|old| {
                    old.history.market() != study.history.market()
                        || old.history.bars().len() != study.history.bars().len()
                }) {
                    self.chart.view = Viewport::latest(study.history.bars().len());
                }
                self.study = Some(std::sync::Arc::new(study));
            }
            Ok(Err(e)) => self.error = e,
            Err(TryRecvError::Empty) => return,
            Err(TryRecvError::Disconnected) => self.error = "后台任务已停止".into(),
        }
        self.pending = None;
    }
    fn library(&mut self, ui: &mut Ui, ctx: &Context) {
        ui.horizontal(|ui| {
            ui.strong("历史行情");
            if ui.button("重新扫描").clicked() {
                self.files = discover(&history_root());
            }
        });
        let mut choice = None;
        egui::ScrollArea::vertical()
            .id_salt("history")
            .max_height((ui.available_height() * 0.25).min(180.))
            .show(ui, |ui| {
                for path in &self.files {
                    let parts: Vec<_> = path
                        .iter()
                        .filter_map(|p| p.to_str()?.split_once('=').map(|(_, v)| v))
                        .collect();
                    let name = parts.join(" · ");
                    if ui
                        .selectable_label(self.selected.as_ref() == Some(path), name)
                        .on_hover_text(path.display().to_string())
                        .clicked()
                    {
                        choice = Some(path.clone());
                    }
                }
                if self.files.is_empty() {
                    ui.label("未找到分区，请拖入行情文件。");
                }
            });
        if let Some(path) = choice {
            self.load(ctx, path);
        }
        ui.separator();
        #[cfg(feature = "legacy-python")]
        if let Some(rx) = &self.directory
            && let Ok(value) = rx.try_recv()
        {
            match value {
                Ok(entries) => self.legacy = entries,
                Err(e) => self.error = e,
            }
            self.directory = None;
        }
        let label = self
            .python
            .as_ref()
            .map(|id| format!("Python · {id}"))
            .unwrap_or_else(|| {
                qc_research::catalogue()
                    .iter()
                    .find(|d| d.id == self.spec.id)
                    .unwrap()
                    .name
                    .into()
            });
        egui::ComboBox::from_id_salt("strategy-picker")
            .width(ui.available_width())
            .selected_text(label)
            .show_ui(ui, |ui| {
                ui.add(
                    egui::TextEdit::singleline(&mut self.filter)
                        .hint_text("搜索策略 · SMC / ATR / 动量"),
                );
                let search = self.filter.trim().to_lowercase();
                for d in qc_research::catalogue() {
                    if !search.is_empty()
                        && !d.name.to_lowercase().contains(&search)
                        && !serde_json::json!(d.id).to_string().contains(&search)
                    {
                        continue;
                    }
                    if ui
                        .selectable_label(
                            self.python.is_none() && self.spec.id == d.id,
                            format!("Rust · {}", d.name),
                        )
                        .clicked()
                    {
                        self.python = None;
                        self.filter.clear();
                        if self.spec.id != d.id {
                            self.spec.inputs = Default::default();
                            self.spec.model.sizing = Sizing::Fixed;
                            if d.id.perpetual_only() && self.spec.model.product == Product::Spot {
                                self.spec.model.product = Product::perpetual();
                            }
                        }
                        self.spec.id = d.id;
                        self.spec.model.average = if d.id == StrategyId::EmaCross {
                            Average::Exponential
                        } else {
                            Average::Simple
                        };
                    }
                }
                #[cfg(feature = "legacy-python")]
                {
                    ui.separator();
                    if self.legacy.is_empty()
                        && ui
                            .add_enabled(
                                self.directory.is_none(),
                                egui::Button::new("加载 Python 内置策略"),
                            )
                            .clicked()
                    {
                        let (tx, rx) = mpsc::channel();
                        self.directory = Some(rx);
                        let ctx = ctx.clone();
                        std::thread::spawn(move || {
                            let _ = tx.send(crate::bridge::catalogue());
                            ctx.request_repaint();
                        });
                    }
                    for entry in &self.legacy {
                        if ui
                            .selectable_label(
                                self.python.as_ref() == Some(&entry.id),
                                format!("Python · {}", entry.name),
                            )
                            .clicked()
                        {
                            self.python = Some(entry.id.clone());
                            self.spec.id = StrategyId::SmaCross;
                            self.spec.model.average = Average::Simple;
                            if entry.capabilities.iter().any(|c| c == "perpetual")
                                && self.spec.model.product == Product::Spot
                            {
                                self.spec.model.product = Product::perpetual();
                            }
                        }
                    }
                }
            });
        let cross = self.python.is_none()
            && matches!(self.spec.id, StrategyId::SmaCross | StrategyId::EmaCross);
        let range = self.spec.id == StrategyId::PaperTradingRangeBreakout;
        let model = &mut self.spec.model;
        ui.horizontal(|ui| {
            ui.selectable_value(&mut model.product, Product::Spot, "现货");
            if ui
                .selectable_label(model.product != Product::Spot, "永续模拟")
                .clicked()
                && model.product == Product::Spot
            {
                model.product = Product::perpetual();
            }
        });
        if cross {
            ui.horizontal_wrapped(|ui| {
                ui.selectable_value(&mut model.sizing, Sizing::Fixed, "数量");
                if ui
                    .selectable_label(matches!(model.sizing, Sizing::Exposure(_)), "敞口")
                    .clicked()
                    && !matches!(model.sizing, Sizing::Exposure(_))
                {
                    model.sizing = Sizing::Exposure(1.);
                }
                if ui
                    .selectable_label(matches!(model.sizing, Sizing::AtrRisk(_)), "ATR 风险")
                    .clicked()
                    && !matches!(model.sizing, Sizing::AtrRisk(_))
                {
                    model.sizing = Sizing::AtrRisk(0.01);
                }
            });
        } else {
            model.sizing = Sizing::Fixed;
        }
        let s = &mut self.spec.settings;
        egui::ScrollArea::vertical()
            .id_salt("strategy")
            .max_height((ui.available_height() - 138.).max(90.))
            .auto_shrink([false, true])
            .show(ui, |ui| {
                egui::Grid::new("settings").num_columns(2).show(ui, |ui| {
                    if cross {
                        ui.label("快速周期");
                        ui.add(egui::DragValue::new(&mut s.fast).range(2..=200));
                        ui.end_row();
                        ui.label("慢速周期");
                        ui.add(egui::DragValue::new(&mut s.slow).range(s.fast + 1..=500));
                        ui.end_row();
                    } else if self.spec.id == StrategyId::SmcStructure {
                        crate::editor::smc(ui, &mut self.spec.smc);
                    } else if !self.spec.id.classic() {
                        crate::editor::fields(ui, self.spec.id, &mut self.spec.inputs);
                    } else if self.python.is_some() {
                        ui.label("策略参数");
                        ui.label("内置默认值");
                        ui.end_row();
                    } else {
                        let p = &mut self.spec.breakout;
                        ui.label(if range {
                            "入场天数"
                        } else {
                            "通道周期"
                        });
                        ui.add(
                            egui::DragValue::new(&mut p.lookback)
                                .range(2..=if range { 365 } else { 300 }),
                        );
                        ui.end_row();
                        if range {
                            ui.label("退出天数");
                            ui.add(egui::DragValue::new(&mut p.exit_days).range(2..=p.lookback));
                            ui.end_row();
                            ui.label("持仓比例");
                            percent(ui, &mut p.exposure, 5., 300.);
                            ui.end_row();
                        }
                        ui.label("突破缓冲");
                        percent(ui, &mut p.buffer, 0., 10.);
                        ui.end_row();
                    }
                    ui.label("初始资金");
                    ui.add(
                        egui::DragValue::new(&mut s.cash)
                            .range(1.0..=1e12)
                            .speed(100.),
                    );
                    ui.end_row();
                    if !range
                        && self.python.is_none()
                        && (self.spec.id.classic() || self.spec.id.fixed_quantity())
                        && !(self.spec.id == StrategyId::SmcStructure && self.spec.smc.risk_sizing)
                        && !self.spec.inputs.get("risk_sizing").map_or_else(
                            || {
                                qc_research::parameters(self.spec.id)
                                    .iter()
                                    .any(|f| f.name == "risk_sizing" && f.default == true)
                            },
                            |value| value != 0.,
                        )
                    {
                        match &mut model.sizing {
                            Sizing::Fixed => {
                                ui.label("每次开仓量");
                                ui.add(
                                    egui::DragValue::new(&mut s.quantity)
                                        .range(0.000001..=1e6)
                                        .speed(0.01)
                                        .max_decimals(6),
                                );
                            }
                            Sizing::Exposure(f) => {
                                ui.label("目标敞口");
                                percent(ui, f, 0.01, 1000.);
                            }
                            Sizing::AtrRisk(f) => {
                                ui.label("风险预算")
                                    .on_hover_text("ATR(14) · 2 倍止损 / 3 倍止盈");
                                percent(ui, f, 0.01, 100.);
                            }
                        }
                        ui.end_row();
                    }
                    if let Product::Perpetual {
                        leverage,
                        margin,
                        maintenance,
                        funding_8h,
                    } = &mut model.product
                    {
                        ui.label("杠杆");
                        ui.add(egui::DragValue::new(leverage).range(1.0..=100.).suffix("×"));
                        ui.end_row();
                        ui.label("保证金比例");
                        percent(ui, margin, 0., 100.);
                        ui.end_row();
                        ui.label("维持保证金率");
                        percent(ui, maintenance, 0., 99.99);
                        ui.end_row();
                        ui.label("8h 资金费率");
                        percent(ui, funding_8h, -1., 1.);
                        ui.end_row();
                    }
                    for (name, rate) in
                        [("手续费 (bp)", &mut s.fee), ("滑点 (bp)", &mut s.slippage)]
                    {
                        let mut bp = *rate * 10000.;
                        ui.label(name);
                        if ui
                            .add(egui::DragValue::new(&mut bp).range(0.0..=1000.0).speed(0.1))
                            .changed()
                        {
                            *rate = bp / 10000.;
                        }
                        ui.end_row();
                    }
                });
            });
        if !matches!(model.sizing, Sizing::Fixed) || model.product != Product::Spot {
            ui.small(format!(
                "名义敞口上限 {:.2}%",
                model.product.exposure_limit() * 100.
            ));
        }
        if ui
            .add_enabled(
                self.study.is_some(),
                egui::Button::new("重新回测").fill(Color32::from_rgb(17, 110, 100)),
            )
            .clicked()
            && let Some(study) = &self.study
        {
            let history = study.history.clone();
            let spec = self.spec;
            let python = self.python.clone();
            self.start(ctx, move || Study::run(history, spec, python));
        }
    }
    fn trades(&mut self, ui: &mut Ui) {
        let Some(study) = &self.study else {
            return;
        };
        let r = &study.replay;
        ui.separator();
        ui.strong(format!("模拟成交  /  {} 笔", r.fills.len()));
        egui::ScrollArea::vertical().id_salt("trades").show_rows(
            ui,
            20.,
            r.fills.len(),
            |ui, rows| {
                for i in rows {
                    let fill = &r.fills[r.fills.len() - i - 1];
                    let (text, color) = if fill.side == Side::Buy {
                        ("买入", GREEN)
                    } else {
                        ("卖出", RED)
                    };
                    let label =
                        format!("{}   {}   × {:.6}", text, price(fill.price), fill.quantity);
                    if ui
                        .selectable_label(false, RichText::new(label).color(color))
                        .on_hover_text(format!(
                            "{} · 第 {} 根 K 线 · 手续费 {:.6}",
                            reason(fill.reason),
                            fill.index + 1,
                            fill.fee
                        ))
                        .clicked()
                    {
                        let range = self.chart.view.range();
                        self.chart
                            .view
                            .pan(fill.index as isize - (range.start + range.len() / 2) as isize);
                    }
                }
            },
        );
    }
}

impl eframe::App for Workspace {
    fn update(&mut self, ctx: &Context, _: &mut eframe::Frame) {
        self.receive();
        if self.pending.is_none()
            && let Some(snapshot) = self.live.take()
        {
            match snapshot {
                Ok(h) => {
                    let (spec, python) = self
                        .study
                        .as_ref()
                        .map(|s| (s.spec, s.python.clone()))
                        .unwrap_or_else(|| (self.spec, self.python.clone()));
                    self.start(ctx, move || Study::run(h, spec, python));
                }
                Err(e) => self.error = format!("行情暂不可用，正在重试：{e}"),
            }
        }
        if self.trace_frames {
            eprintln!(
                "pass={} loaded={} causes={:?}",
                ctx.cumulative_pass_nr(),
                self.study.is_some(),
                ctx.repaint_causes()
            );
        }
        if self.pending.is_none()
            && let Some(file) =
                ctx.input(|i| i.raw.dropped_files.first().and_then(|f| f.path.clone()))
        {
            self.load(ctx, file);
        }
        egui::TopBottomPanel::top("header").show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.set_min_height(42.);
                ui.label(RichText::new("QuantCanvas").size(21.).strong().color(GREEN));
                ui.separator();
                ui.strong("本地研究");
                ui.colored_label(
                    MUTED,
                    if self.live.active() {
                        "公开快照 · 不下单"
                    } else {
                        "离线 · 只读"
                    },
                );
                if self.pending.is_some() {
                    ui.spinner();
                    ui.label("正在加载或回测…");
                }
            });
        });
        egui::TopBottomPanel::top("feed").show(ctx, |ui| {
            ui.horizontal_wrapped(|ui| {
                if self.live.controls(ui, self.pending.is_some()) {
                    self.study = None;
                    self.selected = None;
                    self.error.clear();
                }
                if self.live.active()
                    && let Some(study) = &self.study
                    && ui
                        .add_enabled(
                            self.saving.is_none() && self.pending.is_none(),
                            egui::Button::new("保存近期行情"),
                        )
                        .clicked()
                {
                    let history = study.history.clone();
                    let (tx, rx) = mpsc::channel();
                    self.saving = Some(rx);
                    self.saved.clear();
                    self.error.clear();
                    let ctx = ctx.clone();
                    std::thread::spawn(move || {
                        let result = qc_history_parquet::save_recent(
                            &history_root(),
                            &history,
                            qc_feed::now(),
                        )
                        .map_err(|e| format!("保存失败：{e}"));
                        let _ = tx.send(result);
                        ctx.request_repaint();
                    });
                }
                if self.saving.is_some() {
                    ui.spinner();
                } else if !self.saved.is_empty() {
                    ui.small(&self.saved);
                }
            });
        });
        egui::TopBottomPanel::bottom("status").show(ctx, |ui| {
            ui.horizontal_wrapped(|ui| {
                ui.colored_label(
                    MUTED,
                    "拖动平移    滚轮缩放    双击复位    拖入 Parquet 打开",
                );
                if let Some(study) = &self.study {
                    ui.separator();
                    ui.label(format!(
                        "可见 {} / {}",
                        self.chart.view.range().len(),
                        study.history.bars().len()
                    ));
                    if study.history.gaps() > 0 {
                        ui.colored_label(
                            Color32::YELLOW,
                            format!("{} 处缺口 · 按已有 K 线回放", study.history.gaps()),
                        );
                    }
                }
            });
        });
        egui::SidePanel::left("library")
            .default_width(234.)
            .width_range(204.0..=320.0)
            .show(ctx, |ui| {
                ui.add_space(6.);
                ui.add_enabled_ui(self.pending.is_none(), |ui| self.library(ui, ctx));
                self.trades(ui);
            });
        egui::CentralPanel::default()
            .frame(
                egui::Frame::new()
                    .fill(Color32::from_rgb(9, 16, 26))
                    .inner_margin(14),
            )
            .show(ctx, |ui| {
                if !self.error.is_empty() {
                    ui.colored_label(RED, &self.error);
                }
                let Some(study) = &self.study else {
                    if self.pending.is_none() {
                        ui.centered_and_justified(|ui| {
                            ui.heading("选择历史分区，或拖入 bars.parquet")
                        });
                    }
                    return;
                };
                let market = study.history.market();
                ui.horizontal_wrapped(|ui| {
                    ui.heading(&market.symbol);
                    ui.colored_label(MUTED, format!("{}  /  {}", market.source, market.timeframe));
                    ui.separator();
                    ui.label(if study.model.product == Product::Spot {
                        "现货"
                    } else {
                        "永续模拟"
                    });
                    ui.label(study.title());
                    if self.spec != study.spec || self.python != study.python {
                        ui.colored_label(Color32::YELLOW, "参数已变更，需重新回测");
                    }
                    if study.python.is_none() {
                        ui.checkbox(&mut self.chart.averages, "策略线");
                        if study.id == StrategyId::SmcStructure || !study.replay.marks.is_empty() {
                            ui.checkbox(
                                &mut self.chart.events,
                                if study.id == StrategyId::SmcStructure {
                                    "SMC 聪明钱"
                                } else {
                                    "结构标注"
                                },
                            );
                        }
                    }
                    ui.checkbox(&mut self.chart.markers, "成交");
                    if ui.button("回到末端").clicked() {
                        self.chart.view.pan(isize::MAX);
                    }
                });
                ui.horizontal_wrapped(|ui| {
                    let r = &study.replay;
                    let change = (r.equity / study.settings.cash - 1.) * 100.;
                    ui.label(format!("期末权益  {:.2}", r.equity));
                    ui.colored_label(
                        if change < 0. { RED } else { GREEN },
                        format!("{change:+.3}%"),
                    );
                    ui.label(format!("最大回撤  {:.3}%", r.max_drawdown * 100.));
                    ui.label(format!("手续费  {:.3}", r.fees));
                    ui.label(format!("持仓  {:.6}", r.quantity))
                        .on_hover_text(format!("现金 {:.4} · 均价 {:.6}", r.cash, r.average_price));
                    if study.model.product != Product::Spot {
                        ui.label(format!(
                            "净资金费  {:+.4}   强平  {}",
                            r.funding, r.liquidations
                        ))
                        .on_hover_text("正数为支出，负数为收入");
                    }
                    if study.python.is_none()
                        && study.id.classic()
                        && study.replay.slow.last().is_some_and(|v| !v.is_finite())
                    {
                        ui.label("指标预热不足");
                    }
                });
                ui.separator();
                self.chart.layers.controls(ui, study);
                self.panels.show(ui, study, &mut self.chart);
            });
    }
}

fn percent(ui: &mut Ui, value: &mut f64, min: f64, max: f64) {
    let mut display = *value * 100.;
    if ui
        .add(
            egui::DragValue::new(&mut display)
                .range(min..=max)
                .speed(0.01)
                .max_decimals(4)
                .suffix("%"),
        )
        .changed()
    {
        *value = display / 100.;
    }
}

fn reason(reason: Reason) -> &'static str {
    match reason {
        Reason::Entry => "开仓",
        Reason::Exit => "退出",
        Reason::Reversal => "反向平仓",
        Reason::Rebalance => "调整敞口",
        Reason::Stop => "止损",
        Reason::StopGap => "跳空止损",
        Reason::Profit => "止盈",
        Reason::ProfitGap => "跳空止盈",
        Reason::Liquidation => "强平",
        Reason::Strategy => "策略成交",
    }
}
