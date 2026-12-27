//! Named parameter overrides; only the active strategy's fields are accepted.
use crate::StrategyId;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    collections::{BTreeMap, HashMap},
    sync::LazyLock,
};

#[derive(Serialize, Deserialize, Debug)]
pub struct Field {
    pub name: String,
    pub label: String,
    pub kind: String,
    pub default: Value,
    pub minimum: Option<f64>,
    pub maximum: Option<f64>,
    pub step: Option<f64>,
    #[serde(default)]
    pub choices: Vec<String>,
}
static FIELDS: LazyLock<HashMap<StrategyId, Vec<Field>>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("fields.json")).expect("strategy parameter definitions")
});
pub fn parameters(id: StrategyId) -> &'static [Field] {
    FIELDS.get(&id).map_or(&[], Vec::as_slice)
}

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Inputs([Option<(&'static str, f64)>; 16]);
impl Inputs {
    pub fn get(&self, name: &str) -> Option<f64> {
        self.0.iter().flatten().find(|v| v.0 == name).map(|v| v.1)
    }
    pub fn set(&mut self, field: &'static Field, v: f64) -> Result<(), &'static str> {
        let slot = self
            .0
            .iter_mut()
            .find(|s| s.is_none_or(|p| p.0 == field.name))
            .ok_or("too many parameters")?;
        *slot = Some((field.name.as_str(), v));
        Ok(())
    }
    pub(crate) fn validate(&self, id: StrategyId) -> Result<(), &'static str> {
        for &(name, v) in self.0.iter().flatten() {
            if id == StrategyId::SmcStructure {
                return Err("use spec.smc for SMC parameters");
            }
            let f = parameters(id)
                .iter()
                .find(|f| f.name == name)
                .ok_or("unknown strategy parameter")?;
            if !v.is_finite()
                || f.minimum.is_some_and(|x| v < x)
                || f.maximum.is_some_and(|x| v > x)
                || (f.kind != "number" && v.fract() != 0.)
                || (f.kind == "boolean" && v != 0. && v != 1.)
            {
                return Err("strategy parameter out of range");
            }
        }
        Ok(())
    }
}
impl Serialize for Inputs {
    fn serialize<S: serde::Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        let values: BTreeMap<_, _> = self
            .0
            .iter()
            .flatten()
            .map(|&(k, v)| {
                (
                    k,
                    if matches!(k, "risk_sizing" | "enable_short") {
                        Value::Bool(v != 0.)
                    } else {
                        Value::from(v)
                    },
                )
            })
            .collect();
        values.serialize(s)
    }
}
impl<'de> Deserialize<'de> for Inputs {
    fn deserialize<D: serde::Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        use serde::de::Error;
        let raw = BTreeMap::<String, Value>::deserialize(d)?;
        let mut out = Self::default();
        for (name, v) in raw {
            let field = FIELDS
                .values()
                .flatten()
                .find(|f| f.name == name)
                .ok_or_else(|| D::Error::custom("unknown strategy parameter"))?;
            let number = if field.kind == "boolean" {
                v.as_bool().map(|b| if b { 1. } else { 0. })
            } else {
                v.as_f64()
            }
            .ok_or_else(|| D::Error::custom("invalid parameter type"))?;
            out.set(field, number).map_err(D::Error::custom)?;
        }
        Ok(out)
    }
}
#[derive(Serialize, Deserialize)]
pub(crate) struct Values(BTreeMap<String, f64>);
impl Values {
    pub fn new(id: StrategyId, inputs: Inputs) -> Self {
        Self(
            parameters(id)
                .iter()
                .map(|p| {
                    (
                        p.name.clone(),
                        inputs.get(&p.name).unwrap_or_else(|| {
                            p.default
                                .as_f64()
                                .unwrap_or_else(|| if p.default == true { 1. } else { 0. })
                        }),
                    )
                })
                .collect(),
        )
    }
    pub fn n(&self, key: &str) -> usize {
        self.0[key] as usize
    }
    pub fn v(&self, key: &str) -> f64 {
        self.0[key]
    }
    pub fn flag(&self, key: &str) -> bool {
        self.0.get(key) == Some(&1.)
    }
}
