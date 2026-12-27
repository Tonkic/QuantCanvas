//! Explicit opt-in only. CMC daily observations are market-wide, not instrument flow.
use serde_json::Value;
use std::time::Duration;

#[derive(Debug, Clone, serde::Serialize)]
pub struct Sentiment {
    pub latest: u8,
    pub updated: String,
    pub daily: Vec<(i64, u8)>,
}
impl Sentiment {
    pub fn at(&self, ms: i64) -> Option<u8> {
        let i = self.daily.partition_point(|x| x.0 <= ms).checked_sub(1)?;
        let (day, value) = self.daily[i];
        (ms - day < 86_400_000).then_some(value)
    }
}
fn score(v: &Value) -> Result<u8, &'static str> {
    v["value"]
        .as_u64()
        .filter(|v| *v <= 100)
        .map(|v| v as u8)
        .ok_or("invalid CMC score")
}
fn decode(current: Value, history: Value) -> Result<Sentiment, &'static str> {
    let mut daily = Vec::new();
    for row in history["data"].as_array().ok_or("missing CMC history")? {
        let t = &row["timestamp"];
        let ms = t
            .as_i64()
            .or_else(|| t.as_str()?.parse().ok())
            .filter(|v| *v >= 0)
            .and_then(|v| v.checked_mul(1000))
            .ok_or("invalid CMC timestamp")?;
        daily.push((ms, score(row)?));
    }
    daily.sort_unstable();
    if daily.is_empty() || daily.windows(2).any(|w| w[0].0 == w[1].0) {
        return Err("empty or duplicate CMC history");
    }
    let latest = &current["data"];
    Ok(Sentiment {
        latest: score(latest)?,
        updated: latest["update_time"]
            .as_str()
            .ok_or("missing CMC update time")?
            .into(),
        daily,
    })
}
pub async fn sentiment() -> Result<Sentiment, &'static str> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(12))
        .redirect(reqwest::redirect::Policy::none())
        .user_agent("QuantCanvas/0.1")
        .build()
        .map_err(|_| "CMC TLS error")?;
    let fetch = |path: &'static str| {
        let client = &client;
        async move {
            client
                .get(format!(
                    "https://pro-api.coinmarketcap.com/public-api/v3/fear-and-greed/{path}"
                ))
                .send()
                .await
                .and_then(|r| r.error_for_status())
                .map_err(|_| "CMC 暂不可用")?
                .json::<Value>()
                .await
                .map_err(|_| "CMC 响应格式错误")
        }
    };
    let (a, b) = tokio::try_join!(fetch("latest"), fetch("historical?limit=500"))?;
    decode(a, b)
}
#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn never_fill_missing_history_with_live_values() {
        let head = json!({"data":{"value":81,"update_time":"2026-01-01T00:00:00Z"}});
        let s = decode(
            head.clone(),
            json!({"data":[{"timestamp":"259200","value":55},{"timestamp":86400,"value":23}]}),
        )
        .unwrap();
        assert_eq!(s.at(0), None);
        assert_eq!(s.at(86_400_000), Some(23));
        assert_eq!(s.at(172_800_000), None);
        assert_eq!(s.at(259_200_000), Some(55));
        assert!(decode(head, json!({"data":[{"timestamp":"0","value":101}]})).is_err());
    }
}
