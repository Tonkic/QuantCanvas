use eframe::egui::{self, Ui};
use qc_research::{Bias, EntryMode, Inputs, SmcSettings, StrategyId};

pub fn fields(ui: &mut Ui, id: StrategyId, inputs: &mut Inputs) {
    for f in qc_research::parameters(id) {
        ui.label(&f.label).on_hover_text(&f.name);
        if f.kind == "boolean" {
            let mut value = inputs
                .get(&f.name)
                .map(|v| v != 0.)
                .unwrap_or(f.default == true);
            if ui.checkbox(&mut value, "").changed() {
                inputs
                    .set(f, if value { 1. } else { 0. })
                    .expect("bounded fields");
            }
        } else {
            let mut value = inputs
                .get(&f.name)
                .unwrap_or_else(|| f.default.as_f64().unwrap());
            let mut drag = egui::DragValue::new(&mut value)
                .speed(f.step.unwrap_or(0.01))
                .range(f.minimum.unwrap()..=f.maximum.unwrap());
            if f.kind == "integer" {
                drag = drag.fixed_decimals(0);
            } else {
                drag = drag.max_decimals(6);
            }
            if ui.add(drag).changed() {
                if f.kind == "integer" {
                    value = value.round();
                }
                inputs.set(f, value).expect("bounded fields");
            }
        }
        ui.end_row();
    }
    if ui.small_button("恢复默认参数").clicked() {
        *inputs = Inputs::default();
    }
    ui.end_row();
}

pub fn smc(ui: &mut Ui, p: &mut SmcSettings) {
    ui.label("入场模式");
    egui::ComboBox::from_id_salt("entry-mode")
        .selected_text(if p.entry_mode == EntryMode::StructureBreak {
            "结构突破"
        } else {
            "订单块回测"
        })
        .show_ui(ui, |ui| {
            ui.selectable_value(&mut p.entry_mode, EntryMode::StructureBreak, "结构突破");
            ui.selectable_value(&mut p.entry_mode, EntryMode::OrderBlockRetest, "订单块回测");
        });
    ui.end_row();
    for (name, val, min, max) in [
        ("Swing 确认长度", &mut p.swing_length, 1, 20),
        ("扫掠有效根数", &mut p.setup_window, 1, 100),
        ("位移 ATR 周期", &mut p.atr_period, 2, 100),
    ] {
        ui.label(name);
        ui.add(egui::DragValue::new(val).range(min..=max));
        ui.end_row();
    }
    ui.label("位移 ATR 倍数");
    ui.add(
        egui::DragValue::new(&mut p.displacement_atr)
            .range(0.1..=5.)
            .speed(0.05),
    );
    ui.end_row();
    if p.entry_mode == EntryMode::OrderBlockRetest {
        ui.label("最少确认回撤");
        ui.add(egui::DragValue::new(&mut p.minimum_pullbacks).range(0..=4));
        ui.end_row();
        ui.label("折价 / 溢价过滤");
        ui.checkbox(&mut p.require_value_zone, "");
        ui.end_row();
        ui.label("同向 FVG");
        ui.label("必须");
        ui.end_row();
    } else {
        ui.label("要求同向 FVG");
        ui.checkbox(&mut p.require_fvg, "");
        ui.end_row();
    }
    ui.label("高周期方向");
    egui::ComboBox::from_id_salt("higher")
        .selected_text(p.higher_timeframe.label())
        .show_ui(ui, |ui| {
            for bias in Bias::VALUES {
                ui.selectable_value(&mut p.higher_timeframe, bias, bias.label());
            }
        });
    ui.end_row();
    ui.label("永续允许做空");
    ui.checkbox(&mut p.enable_short, "");
    ui.end_row();
    ui.label("按风险定仓");
    ui.checkbox(&mut p.risk_sizing, "");
    ui.end_row();
    if p.risk_sizing {
        let mut pct = p.risk_fraction * 100.;
        ui.label("每笔风险");
        if ui
            .add(
                egui::DragValue::new(&mut pct)
                    .speed(0.05)
                    .range(0.01..=100.)
                    .suffix("%"),
            )
            .changed()
        {
            p.risk_fraction = pct / 100.;
        }
        ui.end_row();
    }
    ui.label("目标盈亏比");
    ui.add(
        egui::DragValue::new(&mut p.risk_reward)
            .range(0.5..=10.)
            .speed(0.25)
            .suffix(" R"),
    );
    ui.end_row();
    if ui.small_button("恢复默认参数").clicked() {
        *p = SmcSettings::default();
    }
    ui.end_row();
}
