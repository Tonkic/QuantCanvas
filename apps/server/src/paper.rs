use crate::{ApiError, App, Result, User, auth, blocking};
use axum::{
    Extension, Json, Router,
    extract::{Path, Query, State},
    routing::{get, post},
};
use qc_market_data::{Bar, Market};
use qc_paper::{Error, Execution, Run};
use qc_research::Specification;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{collections::HashMap, time::Duration};

impl From<Error> for ApiError {
    fn from(e: Error) -> Self {
        match e {
            Error::Invalid => Self::Invalid,
            Error::NotFound => Self::Missing,
            Error::Stopped => Self::Stopped,
            Error::Conflict => Self::Conflict,
            Error::Gap => Self::Gap,
            Error::Storage => Self::Storage,
            Error::Version => Self::Version,
        }
    }
}
pub fn routes() -> Router<App> {
    Router::new()
        .route("/paper", get(list).post(create))
        .route("/paper/{id}/status", post(status))
        .route("/paper/{id}/advance", post(advance))
        .route("/paper/{id}/fills", get(fills))
        .route("/paper/{id}/orders", get(orders))
        .route("/paper/{id}/rebuild", post(rebuild))
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Create {
    market: Market,
    #[serde(default)]
    spec: Specification,
    #[serde(default)]
    auto: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Status {
    running: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    market: Market,
    bars: Vec<Bar>,
}
#[derive(Deserialize)]
struct Cursor {
    before: Option<i64>,
}
async fn list(State(app): State<App>, Extension(user): Extension<User>) -> Result<Json<Vec<Run>>> {
    blocking(move || Ok(Json(app.ledger.list(user.id)?))).await
}
async fn create(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Json(c): Json<Create>,
) -> Result<Json<Value>> {
    if c.auto {
        qc_feed::validate(&c.market).map_err(|_| ApiError::Invalid)?;
    }
    blocking(move || {
        Ok(Json(
            json!({"id":app.ledger.create(user.id,c.market,c.spec,c.auto)?}),
        ))
    })
    .await
}
async fn rebuild(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    let permit = app.slot()?;
    blocking(move || {
        let _guard = permit;
        let bars = app.ledger.rebuild(user.id, id)?;
        Ok(Json(json!({"verified_bars":bars})))
    })
    .await
}
async fn status(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(s): Json<Status>,
) -> Result<Json<Value>> {
    blocking(move || {
        app.ledger.set_running(user.id, id, s.running)?;
        Ok(Json(json!({"running":s.running})))
    })
    .await
}
async fn advance(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(input): Json<Input>,
) -> Result<Json<Value>> {
    let guard = app.slot()?;
    blocking(move || {
        let _guard = guard;
        let n = app
            .ledger
            .advance(user.id, id, &input.market, &input.bars, qc_feed::now())?;
        Ok(Json(json!({"accepted":n})))
    })
    .await
}
async fn orders(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(q): Query<Cursor>,
) -> Result<Json<Vec<Value>>> {
    blocking(move || {
        Ok(Json(app.ledger.orders(
            user.id,
            id,
            q.before.unwrap_or(i64::MAX),
        )?))
    })
    .await
}
async fn fills(
    State(app): State<App>,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(q): Query<Cursor>,
) -> Result<Json<Vec<Execution>>> {
    blocking(move || {
        Ok(Json(app.ledger.fills(
            user.id,
            id,
            q.before.unwrap_or(i64::MAX),
        )?))
    })
    .await
}

async fn tick(app: &App) -> Result<()> {
    let ledger = app.ledger.clone();
    let path = app.auth.clone();
    let runs = blocking(move || {
        let mut runs = ledger.running()?;
        if !runs.is_empty() {
            let active = auth::enabled_owners(&path, runs.iter().map(|(owner, _, _)| *owner))?;
            runs.retain(|(owner, _, _)| active.contains(owner));
        }
        Ok(runs)
    })
    .await?;
    let mut groups = HashMap::new();
    for (owner, id, m) in runs {
        groups
            .entry((m.source, m.symbol, m.timeframe))
            .or_insert_with(Vec::new)
            .push((owner, id));
    }
    for ((source, symbol, timeframe), runs) in groups {
        let market = Market {
            source,
            symbol,
            timeframe,
        };
        let data = qc_feed::snapshot(&market).await;
        let ledger = app.ledger.clone();
        blocking(move || {
            for (owner, id) in runs {
                let error = match &data {
                    Ok(history) => ledger
                        .synchronize(owner, id, history, qc_feed::now())
                        .err()
                        .map(|e| format!("{e:?}")),
                    Err(_) => Some("Upstream".into()),
                };
                if let Some(e) = error {
                    let _ = ledger.set_error(owner, id, &e);
                }
            }
            Ok(())
        })
        .await?;
    }
    Ok(())
}
pub async fn scheduler(app: App) {
    loop {
        if let Err(e) = tick(&app).await {
            eprintln!("Paper tick: {e:?}");
        }
        tokio::time::sleep(Duration::from_secs(30)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn every_tick_rechecks_owners_and_fails_closed_without_auth() {
        let root = tempfile::tempdir().unwrap();
        let app = App::new(root.path().into(), root.path().join("history")).unwrap();
        // Unsupported source fails locally, so only scheduled runs get an error.
        let m = Market {
            source: "fixture".into(),
            symbol: "BTC/USD".into(),
            timeframe: "1m".into(),
        };
        for owner in [1, 1, 2, 3] {
            let id = app
                .ledger
                .create(owner, m.clone(), Specification::default(), true)
                .unwrap();
            app.ledger.set_running(owner, id, true).unwrap();
        }
        assert!(matches!(tick(&app).await, Err(ApiError::Storage)));
        assert!(!app.auth.exists());
        let db = rusqlite::Connection::open(&app.auth).unwrap();
        db.execute_batch(
            "CREATE TABLE users(id INTEGER PRIMARY KEY, active INTEGER);
            INSERT INTO users VALUES(1,1),(2,0);",
        )
        .unwrap();
        tick(&app).await.unwrap();
        let runs = app.ledger.list(1).unwrap();
        assert_eq!(runs.len(), 2);
        for run in runs {
            assert_eq!(run.error.as_deref(), Some("Upstream"));
            app.ledger.set_error(1, run.id, "paused").unwrap();
        }
        assert_eq!(app.ledger.list(2).unwrap()[0].error, None);
        db.execute("UPDATE users SET active=1-active", []).unwrap();
        tick(&app).await.unwrap();
        for run in app.ledger.list(1).unwrap() {
            assert_eq!(run.error.as_deref(), Some("paused"));
        }
        assert_eq!(
            app.ledger.list(2).unwrap()[0].error.as_deref(),
            Some("Upstream")
        );
        assert_eq!(app.ledger.list(3).unwrap()[0].error, None);
    }

    #[tokio::test]
    #[ignore = "opt-in public Kraken network test"]
    async fn public_tick_and_restart() {
        let root = tempfile::tempdir().unwrap();
        let app = App::new(root.path().into(), root.path().join("history")).unwrap();
        let auth = rusqlite::Connection::open(&app.auth).unwrap();
        auth.execute_batch("CREATE TABLE users(id INTEGER PRIMARY KEY,active INTEGER);INSERT INTO users VALUES(1,1)").unwrap();
        let m = Market {
            source: "kraken".into(),
            symbol: "BTC/USD".into(),
            timeframe: "1m".into(),
        };
        let id = app
            .ledger
            .create(1, m, Specification::default(), true)
            .unwrap();
        app.ledger.set_running(1, id, true).unwrap();
        tick(&app).await.unwrap();
        let initial = app.ledger.list(1).unwrap().pop().unwrap();
        assert_eq!(initial.error, None);
        assert!(initial.summary.bars > 30);
        assert_eq!(initial.summary.fills, 0);
        drop(app);
        let resumed = App::new(root.path().into(), root.path().join("history")).unwrap();
        tick(&resumed).await.unwrap();
        let next = resumed.ledger.list(1).unwrap().pop().unwrap();
        assert_eq!(next.error, None);
        assert_eq!(next.summary.activation_ms, initial.summary.activation_ms);
        assert!((initial.summary.bars..=initial.summary.bars + 1).contains(&next.summary.bars));
    }
}
