//! Deterministic, single-instrument OHLC simulation. No network or persistence.
mod portfolio;
mod risk;
use portfolio::Account;
use qc_market_data::{Bar, History};

#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy, PartialEq, Default)]
pub enum Product {
    #[default]
    Spot,
    Perpetual {
        leverage: f64,
        margin: f64,
        maintenance: f64,
        funding_8h: f64,
    },
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy)]
pub struct Config {
    pub product: Product,
    pub initial_cash: f64,
    pub fee: f64,
    pub slippage: f64,
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Buy,
    Sell,
}
impl Side {
    fn sign(self) -> f64 {
        if self == Self::Buy { 1. } else { -1. }
    }
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy)]
pub struct Bracket {
    pub stop: f64,
    pub target: Option<f64>,
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy)]
pub enum Size {
    Units(f64),
    Risk(f64),
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy)]
pub enum Intent {
    Enter {
        side: Side,
        size: Size,
        bracket: Option<Bracket>,
    },
    Target(f64),
    Tighten(f64),
    Exit,
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reason {
    Entry,
    Exit,
    Reversal,
    Rebalance,
    Stop,
    StopGap,
    Profit,
    ProfitGap,
    Liquidation,
    Strategy,
}
#[derive(serde::Serialize, serde::Deserialize, PartialEq, Clone, Debug)]
pub struct Fill {
    pub index: usize,
    pub side: Side,
    pub price: f64,
    pub quantity: f64,
    pub fee: f64,
    pub reason: Reason,
}
#[derive(serde::Serialize, serde::Deserialize, Debug, Default)]
pub struct Report {
    #[serde(skip)]
    pub fills: Vec<Fill>,
    pub equity: f64,
    pub cash: f64,
    pub quantity: f64,
    pub average: f64,
    pub max_drawdown: f64,
    pub fees: f64,
    pub funding: f64,
    pub liquidations: usize,
}

#[derive(serde::Serialize, serde::Deserialize)]
struct Broker {
    config: Config,
    account: Account,
    bracket: Option<Bracket>,
    report: Report,
}
impl Broker {
    fn price(&self, raw: f64, side: Side) -> f64 {
        raw * (1. + side.sign() * self.config.slippage)
    }
    fn trade(
        &mut self,
        index: usize,
        raw: f64,
        delta: f64,
        reason: Reason,
    ) -> Result<(), &'static str> {
        if delta == 0. {
            return Ok(());
        }
        let side = if delta > 0. { Side::Buy } else { Side::Sell };
        let price = self.price(raw, side);
        let mut quantity = delta.abs();
        // A perpetual buy may be covering a leveraged short. It never spends spot principal.
        if self.config.product == Product::Spot && side == Side::Buy {
            quantity = quantity.min(self.account.cash() / (price * (1. + self.config.fee)));
        }
        if !price.is_finite() || price <= 0. || !quantity.is_finite() {
            return Err("invalid simulated fill");
        }
        if quantity <= 1e-12 && delta != -self.account.units() {
            return Ok(());
        }
        let fee = quantity * price * self.config.fee;
        let fill = Fill {
            index,
            side,
            quantity,
            price,
            fee,
            reason,
        };
        self.account.book(&fill)?;
        self.report.fees += fee;
        self.report.liquidations += usize::from(reason == Reason::Liquidation);
        self.report.fills.push(fill);
        self.bracket = None;
        Ok(())
    }
    fn protect(&mut self, i: usize, low: f64, high: f64, gap: bool) -> Result<(), &'static str> {
        let units = self.account.units();
        if units == 0. {
            return Ok(());
        }
        let sign = units.signum();
        let liquidation = self
            .config
            .product
            .liquidation(self.account.average(), sign);
        let (adverse, favorable) = if units > 0. { (low, high) } else { (high, low) };
        if let Some((price, reason)) =
            risk::trigger(sign, self.bracket, liquidation, adverse, favorable, gap)
        {
            self.trade(i, price, -units, reason)?;
        }
        Ok(())
    }
    // Only the open is supplied here: intrabar prices cannot preempt an opening exit.
    fn execute(&mut self, i: usize, open: f64, intent: Intent) -> Result<(), &'static str> {
        let held = self.account.units();
        let product = self.config.product;
        match intent {
            Intent::Exit => self.trade(i, open, -held, Reason::Exit),
            Intent::Tighten(stop) => {
                if let Some(old) = self.bracket
                    && held != 0.
                    && stop.is_finite()
                {
                    let next = Bracket {
                        stop: if held > 0. {
                            stop.max(old.stop)
                        } else {
                            stop.min(old.stop)
                        },
                        ..old
                    };
                    if next.valid(if held > 0. { Side::Buy } else { Side::Sell }, open) {
                        self.bracket = Some(next);
                    }
                }
                Ok(())
            }
            Intent::Target(f) => {
                if !(-10.0..=10.).contains(&f) || (product == Product::Spot && f < 0.) {
                    return Err("invalid target exposure");
                }
                let cap = product.exposure_limit();
                let reference = self.price(open, if f >= 0. { Side::Buy } else { Side::Sell });
                let target = self.account.equity(open).max(0.) * f.clamp(-cap, cap) / reference;
                self.trade(i, open, target - held, Reason::Rebalance)
            }
            Intent::Enter {
                side,
                size,
                bracket,
            } => {
                if product == Product::Spot && side == Side::Sell {
                    return Err("spot cannot short");
                }
                if held * side.sign() > 0. {
                    return Ok(());
                }
                if held != 0. {
                    self.trade(i, open, -held, Reason::Reversal)?;
                }
                let price = self.price(open, side);
                if bracket.is_some_and(|b| !b.valid(side, price)) {
                    return Ok(());
                }
                let quantity = self.config.units(
                    size,
                    self.account.equity(open),
                    price,
                    bracket.map(|b| b.stop),
                )?;
                self.trade(i, open, side.sign() * quantity, Reason::Entry)?;
                if self.account.units() != 0. {
                    self.bracket = bracket;
                }
                Ok(())
            }
        }
    }
}

/// Each completed bar is delivered once. A final signal has no following open and is not filled.
pub fn simulate(
    history: &History,
    config: Config,
    mut on_close: impl FnMut(usize, &Bar, f64) -> Option<Intent>,
) -> Result<Report, &'static str> {
    let mut sim = Simulator::new(config)?;
    for bar in history.bars() {
        sim.advance(bar, &mut on_close)?;
    }
    Ok(sim.finish())
}

/// Persist only after a successful step. The ledger owns the fill journal.
#[derive(serde::Serialize, serde::Deserialize)]
pub struct Simulator {
    // The ledger owns the rules version. Never trust one from a serialized checkpoint.
    #[serde(skip)]
    legacy_paper_v1: bool,
    broker: Broker,
    peak: f64,
    pending: Option<Intent>,
    last: Option<i64>,
    count: usize,
}
impl Simulator {
    pub fn new(config: Config) -> Result<Self, &'static str> {
        config.validate()?;
        let account = Account::new(config.product, config.initial_cash);
        let report = Report {
            cash: config.initial_cash,
            equity: config.initial_cash,
            ..Report::default()
        };
        Ok(Self {
            legacy_paper_v1: false,
            broker: Broker {
                config,
                account,
                bracket: None,
                report,
            },
            peak: config.initial_cash,
            pending: None,
            last: None,
            count: 0,
        })
    }
    /// Only for continuing an existing v1 Paper journal, not a user-settable backtest option.
    pub fn use_legacy_paper_v1(&mut self) {
        self.legacy_paper_v1 = true;
    }
    pub fn report(&self) -> &Report {
        &self.broker.report
    }
    pub fn finish(self) -> Report {
        self.broker.report
    }
    pub fn take_fills(&mut self) -> Vec<Fill> {
        std::mem::take(&mut self.broker.report.fills)
    }
    pub fn pending(&self) -> Option<Intent> {
        self.pending
    }
    pub fn count(&self) -> usize {
        self.count
    }
    pub fn last(&self) -> Option<i64> {
        self.last
    }
    pub fn advance(
        &mut self,
        b: &Bar,
        on_close: impl FnOnce(usize, &Bar, f64) -> Option<Intent>,
    ) -> Result<(), &'static str> {
        if self.last.is_some_and(|ms| ms >= b.open_ms) {
            return Err("out of order replay");
        }
        let i = self.count;
        let broker = &mut self.broker;
        const EIGHT_HOURS: i64 = 28_800_000;
        let bucket = self.last.unwrap_or(b.open_ms) / EIGHT_HOURS;
        let next = b.open_ms / EIGHT_HOURS;
        if next > bucket {
            broker.report.funding += broker.account.settle(next - bucket, b.open);
        }
        broker.protect(i, b.open, b.open, true)?;
        if let Some(intent) = self.pending.take() {
            broker.execute(i, b.open, intent)?;
            // A stop can be valid against the slipped fill but already crossed at the
            // raw open. Resolve that gap before inspecting the high/low of this bar.
            if !self.legacy_paper_v1 && matches!(intent, Intent::Enter { .. } | Intent::Target(_)) {
                broker.protect(i, b.open, b.open, true)?;
            }
        }
        broker.protect(i, b.low, b.high, false)?;
        let equity = broker.account.equity(b.close);
        if !equity.is_finite()
            || !broker.report.fees.is_finite()
            || !broker.report.funding.is_finite()
        {
            return Err("non-finite account result");
        }
        self.peak = self.peak.max(equity);
        broker.report.equity = equity;
        broker.report.max_drawdown = broker.report.max_drawdown.max(1. - equity / self.peak);
        broker.report.cash = broker.account.cash();
        broker.report.quantity = broker.account.units();
        broker.report.average = broker.account.average();
        self.pending = on_close(i, b, broker.report.quantity);
        self.last = Some(b.open_ms);
        self.count += 1;
        Ok(())
    }
}
