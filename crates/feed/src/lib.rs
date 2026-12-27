//! Public, credential-free spot connectors. Quotes never enter the closed-bar stream.
mod cmc;
pub use cmc::{Sentiment, sentiment};
use futures_util::{SinkExt, StreamExt};
use qc_market_data::{Bar, History, Market};
use serde_json::{Value, json};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::time::timeout;
use tokio_tungstenite::{connect_async, tungstenite::Message};

pub const VENUES: [&str; 2] = ["kraken", "coinbase"];
pub const PAIRS: [&str; 3] = ["BTC/USD", "ETH/USD", "SOL/USD"];
pub const PERIODS: [&str; 5] = ["1m", "5m", "15m", "1h", "1d"];
pub fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64
}
pub fn validate(m: &Market) -> Result<(), &'static str> {
    if !VENUES.contains(&m.source.as_str())
        || !PAIRS.contains(&m.symbol.as_str())
        || !PERIODS.contains(&m.timeframe.as_str())
    {
        return Err("unsupported public market");
    }
    Ok(())
}
fn num(v: &Value) -> Result<f64, &'static str> {
    v.as_f64()
        .or_else(|| v.as_str()?.parse().ok())
        .filter(|x| x.is_finite())
        .ok_or("invalid number")
}
fn decode(m: &Market, v: &Value, as_of: i64) -> Result<History, &'static str> {
    validate(m)?;
    let kraken = m.source == "kraken";
    let rows = if kraken {
        if !v["error"].as_array().is_some_and(Vec::is_empty) {
            return Err("Kraken rejected market");
        }
        let data = v["result"]
            .as_object()
            .and_then(|obj| obj.values().find_map(Value::as_array))
            .ok_or("missing OHLC")?;
        &data[..data.len().saturating_sub(1)]
    } else {
        v.as_array().ok_or("missing candles")?.as_slice()
    };
    let mut bars = Vec::with_capacity(rows.len());
    for row in rows {
        let open_ms = row[0]
            .as_i64()
            .and_then(|t| t.checked_mul(1000))
            .ok_or("bad timestamp")?;
        let (o, h, l, vol) = if kraken { (1, 2, 3, 6) } else { (3, 2, 1, 5) };
        bars.push(Bar {
            open_ms,
            open: num(&row[o])?,
            high: num(&row[h])?,
            low: num(&row[l])?,
            close: num(&row[4])?,
            volume: num(&row[vol])?,
        });
    }
    bars.sort_by_key(|b| b.open_ms);
    History::completed(m.clone(), bars, as_of)
}

pub async fn snapshot(m: &Market) -> Result<History, &'static str> {
    validate(m)?;
    let interval = m.interval_ms()? / 1000;
    let url = if m.source == "kraken" {
        format!(
            "https://api.kraken.com/0/public/OHLC?pair={}&interval={}",
            m.symbol.replace("BTC", "XBT").replace('/', ""),
            interval / 60
        )
    } else {
        format!(
            "https://api.exchange.coinbase.com/products/{}/candles?granularity={interval}",
            m.symbol.replace('/', "-")
        )
    };
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(12))
        .redirect(reqwest::redirect::Policy::none())
        .user_agent("QuantCanvas/0.1")
        .build()
        .map_err(|_| "TLS init failed")?;
    let as_of = now();
    let v = client
        .get(url)
        .send()
        .await
        .and_then(|r| r.error_for_status())
        .map_err(|_| "public OHLC request failed")?
        .json()
        .await
        .map_err(|_| "invalid market response")?;
    decode(m, &v, as_of)
}

#[derive(Debug, Clone, Copy, serde::Serialize)]
pub struct Quote {
    pub bid: f64,
    pub ask: f64,
    pub last: f64,
    pub received_ms: i64,
}
fn parse_quote(m: &Market, v: &Value) -> Result<Option<Quote>, &'static str> {
    if v["success"] == false || v["type"] == "error" {
        return Err("subscription rejected");
    }
    let (bid, ask, last) = if m.source == "kraken" {
        let data = &v["data"][0];
        if v["channel"] != "ticker" || data["symbol"] != m.symbol {
            return Ok(None);
        }
        (num(&data["bid"])?, num(&data["ask"])?, num(&data["last"])?)
    } else {
        if v["type"] != "ticker" || v["product_id"] != m.symbol.replace('/', "-") {
            return Ok(None);
        }
        (
            num(&v["best_bid"])?,
            num(&v["best_ask"])?,
            num(&v["price"])?,
        )
    };
    if bid <= 0. || ask < bid || last <= 0. {
        return Err("invalid quote");
    }
    Ok(Some(Quote {
        bid,
        ask,
        last,
        received_ms: now(),
    }))
}
/// A caller can drop this future to cancel a subscription. Callers own reconnect policy.
pub async fn quotes(m: &Market, mut send: impl FnMut(Quote)) -> Result<(), &'static str> {
    validate(m)?;
    let (url, subscribe) = if m.source == "kraken" {
        (
            "wss://ws.kraken.com/v2",
            json!({"method":"subscribe","params":{"channel":"ticker","symbol":[m.symbol]}}),
        )
    } else {
        (
            "wss://ws-feed.exchange.coinbase.com",
            json!({"type":"subscribe","product_ids":[m.symbol.replace('/',"-")],"channels":["ticker","heartbeat"]}),
        )
    };
    let (mut stream, _) = timeout(Duration::from_secs(12), connect_async(url))
        .await
        .map_err(|_| "ticker timeout")?
        .map_err(|_| "ticker unavailable")?;
    stream
        .send(Message::Text(subscribe.to_string().into()))
        .await
        .map_err(|_| "subscription failed")?;
    loop {
        let frame = timeout(Duration::from_secs(35), stream.next())
            .await
            .map_err(|_| "ticker stale")?
            .ok_or("ticker closed")?
            .map_err(|_| "ticker disconnected")?;
        if let Message::Text(text) = frame
            && let Some(q) = parse_quote(
                m,
                &serde_json::from_str(&text).map_err(|_| "invalid ticker")?,
            )?
        {
            send(q);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn market(source: &str) -> Market {
        Market {
            source: source.into(),
            symbol: "BTC/USD".into(),
            timeframe: "1m".into(),
        }
    }
    #[test]
    fn providers_agree_and_exclude_unclosed() {
        let k=decode(&market("kraken"),&json!({"error":[],"result":{"XXBTZUSD":[[0,"2","3","1","2","2","6",1],[60,"3","3","1","2","2","4",1]],"last":60}}),120000).unwrap();
        let c = decode(
            &market("coinbase"),
            &json!([[60, 1, 3, 3, 2, 4], [0, 1, 3, 2, 2, 6]]),
            61000,
        )
        .unwrap();
        assert_eq!(c.bars(), k.bars());
        assert_eq!(k.bars()[0].volume, 6.);
        assert!(validate(&market("localhost")).is_err());
    }
    #[test]
    fn quotes_are_routed_by_symbol() {
        let mut v = json!({"type":"ticker","product_id":"BTC-USD","best_bid":"10","best_ask":"11","price":"10.5"});
        assert_eq!(
            parse_quote(&market("coinbase"), &v).unwrap().unwrap().last,
            10.5
        );
        v["product_id"] = json!("ETH-USD");
        assert!(parse_quote(&market("coinbase"), &v).unwrap().is_none());
        assert!(
            parse_quote(
                &market("kraken"),
                &json!({"channel":"ticker","data":[{"symbol":"BTC/USD","bid":3,"ask":2,"last":3}]})
            )
            .is_err()
        );
    }
}
