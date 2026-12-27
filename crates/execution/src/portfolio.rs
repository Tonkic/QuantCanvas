//! Accounting for a single instrument. Only fills and settlement can change the account.
use crate::{Fill, Product, Side};

#[derive(serde::Serialize, serde::Deserialize)]
pub(super) struct Account {
    product: Product,
    cash: f64,
    units: f64,
    average: f64,
}

impl Account {
    pub fn new(product: Product, cash: f64) -> Self {
        Self {
            product,
            cash,
            units: 0.,
            average: 0.,
        }
    }
    pub fn units(&self) -> f64 {
        self.units
    }
    pub fn average(&self) -> f64 {
        self.average
    }
    pub fn cash(&self) -> f64 {
        self.cash
    }
    pub fn equity(&self, mark: f64) -> f64 {
        let basis = if self.product == Product::Spot {
            0.
        } else {
            self.average
        };
        self.cash + self.units * (mark - basis)
    }
    pub fn settle(&mut self, periods: i64, price: f64) -> f64 {
        let Product::Perpetual { funding_8h, .. } = self.product else {
            return 0.;
        };
        let amount = self.units * price * funding_8h * periods as f64;
        self.cash -= amount;
        amount
    }
    pub fn book(&mut self, fill: &Fill) -> Result<(), &'static str> {
        let delta = if fill.side == Side::Buy {
            fill.quantity
        } else {
            -fill.quantity
        };
        let next = self.units + delta;
        let reducing = self.units != 0. && self.units.signum() != delta.signum();
        let mut cash = self.cash - fill.fee;
        if self.product == Product::Spot {
            cash -= delta * fill.price;
            if next < 0. || cash < -1e-12 * self.cash.abs().max(1.) {
                return Err("unfunded spot fill");
            }
            cash = cash.max(0.);
        } else if reducing {
            let closed = self.units.abs().min(delta.abs());
            cash += closed * (fill.price - self.average) * self.units.signum();
        }
        let average = if next == 0. {
            0.
        } else if self.units == 0. || next.signum() != self.units.signum() {
            fill.price
        } else if reducing {
            self.average
        } else {
            self.average + (fill.price - self.average) * (delta / next)
        };
        if ![cash, next, average].iter().all(|v| v.is_finite()) {
            return Err("portfolio overflow");
        }
        self.units = next;
        self.average = average;
        self.cash = cash;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Reason;
    #[test]
    fn add_reduce_reverse_and_cover() {
        let mut a = Account::new(Product::perpetual(), 1000.);
        let fill = |side, quantity, price| Fill {
            index: 0,
            side,
            quantity,
            price,
            fee: 1.,
            reason: Reason::Rebalance,
        };
        a.book(&fill(Side::Buy, 2., 100.)).unwrap();
        a.book(&fill(Side::Buy, 2., 120.)).unwrap();
        assert_eq!(a.average(), 110.);
        a.book(&fill(Side::Sell, 1., 105.)).unwrap();
        assert_eq!((a.cash(), a.average()), (992., 110.));
        a.book(&fill(Side::Sell, 5., 115.)).unwrap();
        assert_eq!((a.units(), a.average(), a.equity(110.)), (-2., 115., 1016.));
        a.book(&fill(Side::Buy, 2., 110.)).unwrap();
        assert_eq!((a.cash(), a.units(), a.average()), (1015., 0., 0.));
    }
}
