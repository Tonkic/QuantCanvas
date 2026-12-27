use qc_execution::{Bracket, Intent, Product, Side, Size};
use qc_indicators::Average;

#[derive(serde::Serialize, serde::Deserialize, Clone, Copy, Debug, Default, PartialEq)]
pub enum Sizing {
    #[default]
    Fixed,
    Exposure(f64),
    AtrRisk(f64),
}

#[derive(serde::Serialize, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Model {
    pub product: Product,
    pub average: Average,
    pub sizing: Sizing,
}

impl Model {
    pub(super) fn signal(
        self,
        side: Side,
        close: f64,
        atr: Option<f64>,
        units: f64,
    ) -> Option<Intent> {
        if side == Side::Sell && self.product == Product::Spot {
            return Some(Intent::Exit);
        }
        let sign = if side == Side::Buy { 1. } else { -1. };
        let (size, bracket) = match self.sizing {
            Sizing::Fixed => (Size::Units(units), None),
            Sizing::Exposure(f) => return Some(Intent::Target(f * sign)),
            Sizing::AtrRisk(risk) => {
                let distance = atr.filter(|v| *v > 0.)?;
                (
                    Size::Risk(risk),
                    Some(Bracket {
                        stop: close - sign * 2. * distance,
                        target: Some(close + sign * 3. * distance),
                    }),
                )
            }
        };
        Some(Intent::Enter {
            side,
            size,
            bracket,
        })
    }
}
