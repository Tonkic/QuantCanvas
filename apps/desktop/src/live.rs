use eframe::egui::{self, Context, Ui};
use qc_feed::{PAIRS, PERIODS, Quote, VENUES, now};
use qc_market_data::{History, Market};
use std::{sync::Arc, time::Duration};
use tokio::sync::watch;

struct Subscription {
    bars: watch::Receiver<Result<Option<Arc<History>>, &'static str>>,
    quote: watch::Receiver<Result<Option<Quote>, &'static str>>,
    _cancel: tokio::sync::oneshot::Sender<()>,
}
impl Subscription {
    fn start(ctx: Context, m: Market) -> Self {
        let (bt, bars) = watch::channel(Ok(None));
        let (qt, quote) = watch::channel(Ok(None));
        let (exit, cancel) = tokio::sync::oneshot::channel();
        std::thread::spawn(move || {
            let Ok(runtime) = tokio::runtime::Builder::new_current_thread()
                .enable_all()
                .build()
            else {
                return;
            };
            runtime.block_on(async move {
                let candles = async {
                    let period = m.interval_ms().unwrap();
                    let mut latest = None;
                    loop {
                        let delay = match qc_feed::snapshot(&m).await {
                            Ok(history) => {
                                let last = history.bars().last().unwrap().open_ms;
                                if latest != Some(last) {
                                    let _ = bt.send_replace(Ok(Some(Arc::new(history))));
                                    latest = Some(last);
                                    ctx.request_repaint();
                                }
                                (last + 2 * period + 2500 - now()).clamp(10000, period + 2500)
                            }
                            Err(e) => {
                                let _ = bt.send_replace(Err(e));
                                latest = None;
                                ctx.request_repaint();
                                15000
                            }
                        };
                        tokio::time::sleep(Duration::from_millis(delay as u64)).await;
                    }
                };
                let ticker = async {
                    loop {
                        let error = qc_feed::quotes(&m, |value| {
                            let _ = qt.send_replace(Ok(Some(value)));
                            ctx.request_repaint_after(Duration::from_millis(150));
                        })
                        .await
                        .err()
                        .unwrap_or("ticker offline");
                        let _ = qt.send_replace(Err(error));
                        ctx.request_repaint();
                        tokio::time::sleep(Duration::from_secs(8)).await;
                    }
                };
                tokio::select! {_=cancel=>{},_=ticker=>{},_=candles=>{}}
            });
        });
        Self {
            bars,
            quote,
            _cancel: exit,
        }
    }
}
#[derive(Default)]
pub struct Live {
    source: usize,
    symbol: usize,
    period: usize,
    subscription: Option<Subscription>,
}
impl Live {
    pub fn stop(&mut self) {
        self.subscription = None;
    }
    pub fn active(&self) -> bool {
        self.subscription.is_some()
    }
    pub fn take(&mut self) -> Option<Result<Arc<History>, &'static str>> {
        let sub = self.subscription.as_mut()?;
        if !sub.bars.has_changed().unwrap_or(false) {
            return None;
        }
        sub.bars.borrow_and_update().clone().transpose()
    }
    pub fn controls(&mut self, ui: &mut Ui, busy: bool) -> bool {
        let mut changed = false;
        for (id, values, index) in [
            ("venue", VENUES.as_slice(), &mut self.source),
            ("symbol", PAIRS.as_slice(), &mut self.symbol),
            ("period", PERIODS.as_slice(), &mut self.period),
        ] {
            ui.add_enabled_ui(self.subscription.is_none(), |ui| {
                egui::ComboBox::from_id_salt(id)
                    .width(75.)
                    .selected_text(values[*index])
                    .show_ui(ui, |ui| {
                        for (i, value) in values.iter().enumerate() {
                            ui.selectable_value(index, i, *value);
                        }
                    });
            });
        }
        if self.subscription.is_none() {
            if ui
                .add_enabled(!busy, egui::Button::new("连接公开行情"))
                .clicked()
            {
                let m = Market {
                    source: VENUES[self.source].into(),
                    symbol: PAIRS[self.symbol].into(),
                    timeframe: PERIODS[self.period].into(),
                };
                self.subscription = Some(Subscription::start(ui.ctx().clone(), m));
                changed = true;
            }
        } else if ui.add_enabled(!busy, egui::Button::new("断开")).clicked() {
            self.stop();
        }
        if let Some(sub) = &self.subscription {
            match *sub.quote.borrow() {
                Ok(Some(q)) => {
                    let age = now() - q.received_ms;
                    if age > 35000 {
                        ui.colored_label(egui::Color32::YELLOW, "报价已过期");
                    } else {
                        ui.monospace(format!(
                            "最新 {:.2}  买 {:.2}  卖 {:.2}",
                            q.last, q.bid, q.ask
                        ));
                        ui.ctx()
                            .request_repaint_after(Duration::from_millis((35001 - age) as u64));
                    }
                }
                Ok(None) => {
                    ui.label("等待报价…");
                }
                Err(_) => {
                    ui.colored_label(egui::Color32::YELLOW, "报价断开 · 同源重试");
                }
            }
        }
        changed
    }
}
