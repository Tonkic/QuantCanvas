use crate::{ApiError, App, Result, User, auth, blocking};
use axum::{
    Extension, Json,
    extract::{
        Query, State,
        ws::{Message, WebSocketUpgrade},
    },
    response::Response,
};
use qc_market_data::{Bar, Market};
use qc_research::{Runner, Specification};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{path::Path, time::Duration};

fn scan_archive(
    root: &Path,
    m: &Market,
    visit: impl FnMut(&Bar) -> std::result::Result<(), &'static str>,
) -> Result<()> {
    let safe = |s: &str| {
        !s.is_empty()
            && s.len() <= 64
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b".-_".contains(&b))
    };
    if !safe(&m.source)
        || !safe(&m.timeframe)
        || !m.symbol.contains('/')
        || !m.symbol.split(['/', ':']).all(safe)
    {
        return Err(ApiError::Invalid);
    }
    let root = root.canonicalize().map_err(|_| ApiError::Missing)?;
    let path = root
        .join(format!("source={}", m.source))
        .join(format!("symbol={}", m.symbol.replace(['/', ':'], "-")))
        .join(format!("timeframe={}", m.timeframe))
        .join("bars.parquet")
        .canonicalize()
        .map_err(|_| ApiError::Missing)?;
    if !path.starts_with(&root) {
        return Err(ApiError::Invalid);
    }
    let market =
        qc_history_parquet::scan(&path, qc_feed::now(), visit).map_err(|_| ApiError::Invalid)?;
    if &market != m {
        return Err(ApiError::Conflict);
    }
    Ok(())
}
#[derive(Deserialize)]
pub struct Page {
    source: String,
    symbol: String,
    timeframe: String,
    before: Option<i64>,
    limit: Option<usize>,
}
pub async fn bars(State(app): State<App>, Query(q): Query<Page>) -> Result<Json<Value>> {
    let slots = app.slot()?;
    blocking(move || {
        let _guard = slots;
        let market = Market {
            source: q.source,
            symbol: q.symbol,
            timeframe: q.timeframe,
        };
        let before = q.before.unwrap_or(i64::MAX);
        let limit = q.limit.unwrap_or(500).clamp(1, 2000);
        let mut page = std::collections::VecDeque::with_capacity(limit);
        let mut more = false;
        scan_archive(&app.history, &market, |bar| {
            if bar.open_ms < before {
                if page.len() == limit {
                    page.pop_front();
                    more = true;
                }
                page.push_back(*bar);
            }
            Ok(())
        })?;
        Ok(Json(json!({"market":market,"bars":page,"has_more":more})))
    })
    .await
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Backtest {
    market: Market,
    #[serde(default)]
    spec: Specification,
    start_ms: Option<i64>,
    end_ms: Option<i64>,
}
pub async fn backtest(State(app): State<App>, Json(input): Json<Backtest>) -> Result<Json<Value>> {
    let slots = app.slot()?;
    blocking(move || {
        let _guard = slots;
        let spec = input.spec.normalized().map_err(|_| ApiError::Invalid)?;
        let interval = input.market.interval_ms().map_err(|_| ApiError::Invalid)?;
        let mut runner = Runner::for_interval(spec, interval).map_err(|_| ApiError::Invalid)?;
        let start = input.start_ms.unwrap_or(0);
        let end = input.end_ms.unwrap_or(i64::MAX);
        if start >= end {
            return Err(ApiError::Invalid);
        }
        let mut first_ms = None;
        let mut recent = std::collections::VecDeque::with_capacity(100);
        let mut annotations = std::collections::VecDeque::with_capacity(500);
        let mut count = 0usize;
        scan_archive(&app.history, &input.market, |bar| {
            if !(start..end).contains(&bar.open_ms) {
                return Ok(());
            }
            first_ms.get_or_insert(bar.open_ms);
            runner.advance(bar, true)?;
            for mark in runner.marks() {
                if annotations.len() == 500 {
                    annotations.pop_front();
                }
                annotations.push_back(*mark);
            }
            if !runner.report().fills.is_empty() {
                for fill in runner.take_fills() {
                    count += 1;
                    if recent.len() == 100 {
                        recent.pop_front();
                    }
                    recent.push_back(fill);
                }
            }
            Ok(())
        })?;
        if runner.count() < 3 {
            return Err(ApiError::Invalid);
        }
        Ok(Json(json!({
            "market":input.market,"spec":spec,"bars":runner.count(),
            "first_ms":first_ms,"last_ms":runner.last(),
            "report":runner.report(),"fill_count":count,"recent_fills":recent,
            "recent_annotations": annotations,
        })))
    })
    .await
}
pub async fn snapshot(State(app): State<App>, Query(m): Query<Market>) -> Result<Json<Value>> {
    let _guard = app.slot()?;
    qc_feed::validate(&m).map_err(|_| ApiError::Invalid)?;
    let h = qc_feed::snapshot(&m)
        .await
        .map_err(|_| ApiError::Upstream)?;
    Ok(Json(json!({"market":m,"bars":h.bars(),"gaps":h.gaps()})))
}

pub async fn stream(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Query(m): Query<Market>,
    ws: WebSocketUpgrade,
) -> Result<Response> {
    qc_feed::validate(&m).map_err(|_| ApiError::Invalid)?;
    let permit = app
        .streams
        .clone()
        .try_acquire_owned()
        .map_err(|_| ApiError::Busy)?;
    Ok(ws.max_message_size(1024).on_upgrade(move|mut socket|async move{
        let _guard=permit;
        // No metadata/quote before an explicit session-bound first frame.
        let Ok(Some(Ok(Message::Text(token))))=tokio::time::timeout(Duration::from_secs(5),socket.recv()).await else{return};
        if !auth::valid(&user,&token){return;}
        let (tx,mut rx)=tokio::sync::watch::channel(None);
        let feed=qc_feed::quotes(&m,|v|{tx.send_replace(Some(v));});
        tokio::pin!(feed);
        let mut verify=tokio::time::interval(Duration::from_secs(30));
        loop {tokio::select!{
            _=&mut feed=>break,
            message=socket.recv()=>if !matches!(message,Some(Ok(Message::Pong(_)|Message::Ping(_)))){break},
            _=verify.tick()=>{
                let path=app.auth.clone();let hash=user.session.clone();
                if blocking(move||auth::lookup(&path,&hash)).await.is_err(){break;}
            },
            value=rx.changed()=>{
                if value.is_err(){break;}
                let text=json!({"market":m,"quote":*rx.borrow_and_update()}).to_string();
                if !matches!(tokio::time::timeout(Duration::from_secs(4),socket.send(Message::Text(text.into()))).await,Ok(Ok(()))){break;}
            }
        }}
    }))
}
