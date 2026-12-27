//! Optional local-only console. The proxy/integrated mode keeps auth read-only.
use crate::{ApiError, App, Result, User, auth, blocking};
use argon2::{Argon2, PasswordHash, PasswordHasher, PasswordVerifier, password_hash::SaltString};
use axum::{
    Extension, Json, Router,
    extract::{DefaultBodyLimit, Request, State},
    http::{HeaderValue, Method, header},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
};
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior, params};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{net::SocketAddr, path::Path};

impl From<rusqlite::Error> for ApiError {
    fn from(_: rusqlite::Error) -> Self {
        Self::Storage
    }
}

fn connect(path: &Path) -> Result<Connection> {
    // Never recreate an identity store deleted while the scheduler is running.
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.execute_batch("PRAGMA foreign_keys=ON;")?;
    Ok(db)
}

fn empty(db: &Connection) -> Result<bool> {
    Ok(db.query_row("SELECT NOT EXISTS(SELECT 1 FROM users)", [], |r| r.get(0))?)
}

fn initialize(app: &App) -> Result<()> {
    if !app.auth.try_exists().map_err(|_| ApiError::Storage)? {
        if app.ledger.has_runs()? {
            return Err(ApiError::Conflict);
        }
        // Compatible with the IF NOT EXISTS baseline. Never stamp an Alembic revision.
        Connection::open(&app.auth)?.execute_batch(include_str!("accounts.sql"))?;
    }
    let db = connect(&app.auth)?;
    if empty(&db)? && app.ledger.has_runs()? {
        return Err(ApiError::Conflict);
    }
    db.prepare("SELECT u.username,u.role,u.active,u.password_hash,u.last_login_at,s.csrf_hash,
                s.token_hash,s.created_at,s.expires_at FROM users u JOIN sessions s ON s.user_id=u.id")?;
    Ok(())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Credentials {
    username: String,
    password: String,
}
impl Credentials {
    fn validate(&self) -> Result<()> {
        if !(3..=64).contains(&self.username.chars().count())
            || !(10..=256).contains(&self.password.chars().count())
            || !self
                .username
                .chars()
                .all(|c| c.is_alphanumeric() || "_.@+-".contains(c))
        {
            return Err(ApiError::Invalid);
        }
        Ok(())
    }
}

async fn status(State(app): State<App>) -> Result<Json<Value>> {
    blocking(move || Ok(Json(json!({"setup_required":empty(&connect(&app.auth)?)?})))).await
}

async fn bootstrap(State(app): State<App>, Json(c): Json<Credentials>) -> Result<Json<Value>> {
    c.validate()?;
    let permit = app.slot()?;
    blocking(move || {
        let _permit = permit;
        let mut db = connect(&app.auth)?;
        if !empty(&db)? || app.ledger.has_runs()? {
            return Err(ApiError::Conflict);
        }
        let salt =
            SaltString::encode_b64(&rand::random::<[u8; 16]>()).map_err(|_| ApiError::Storage)?;
        let encoded = Argon2::default()
            .hash_password(c.password.as_bytes(), &salt)
            .map_err(|_| ApiError::Storage)?
            .to_string();
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        if !empty(&tx)? {
            return Err(ApiError::Conflict);
        }
        tx.execute(
            "INSERT INTO users(username,password_hash,role,created_at)
                    VALUES(?,?,'admin',strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
            params![c.username, encoded],
        )?;
        tx.commit()?;
        Ok(Json(json!({"ok":true})))
    })
    .await
}

fn cookies(body: Value, token: &str, csrf: &str, age: u32) -> Response {
    let mut response = Json(body).into_response();
    for (name, value, extra) in [("qc_session", token, "; HttpOnly"), ("qc_csrf", csrf, "")] {
        let text = format!("{name}={value}; Path=/; SameSite=Strict; Max-Age={age}{extra}");
        response.headers_mut().append(
            header::SET_COOKIE,
            HeaderValue::from_str(&text).expect("hex tokens"),
        );
    }
    response
}

async fn login(State(app): State<App>, Json(c): Json<Credentials>) -> Result<Response> {
    c.validate()?;
    let permit = app.slot()?;
    blocking(move || {
        let _permit = permit;
        let mut db = connect(&app.auth)?;
        let (id, hash): (i64, String) = db
            .query_row(
                "SELECT id,password_hash FROM users WHERE username=? COLLATE NOCASE AND active=1",
                [&c.username],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?
            .ok_or(ApiError::Unauthorized)?;
        let encoded = PasswordHash::new(&hash).map_err(|_| ApiError::Unauthorized)?;
        Argon2::default()
            .verify_password(c.password.as_bytes(), &encoded)
            .map_err(|_| ApiError::Unauthorized)?;
        let token = format!(
            "{:032x}{:032x}",
            rand::random::<u128>(),
            rand::random::<u128>()
        );
        let csrf = format!(
            "{:032x}{:032x}",
            rand::random::<u128>(),
            rand::random::<u128>()
        );
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        if tx.execute(
            "UPDATE users SET last_login_at=strftime('%Y-%m-%dT%H:%M:%f+00:00','now')
                       WHERE id=? AND active=1 AND password_hash=?",
            params![id, hash],
        )? != 1
        {
            return Err(ApiError::Unauthorized);
        }
        tx.execute(
            "DELETE FROM sessions WHERE user_id=? AND julianday(expires_at)<=julianday('now')",
            [id],
        )?;
        tx.execute(
            "INSERT INTO sessions(token_hash,user_id,csrf_hash,expires_at,created_at)
                    VALUES(?,?,?,strftime('%Y-%m-%dT%H:%M:%f+00:00','now','+7 days'),
                    strftime('%Y-%m-%dT%H:%M:%f+00:00','now'))",
            params![auth::digest(&token), id, auth::digest(&csrf)],
        )?;
        tx.commit()?;
        Ok(cookies(json!({"ok":true}), &token, &csrf, 604800))
    })
    .await
}

async fn me(State(app): State<App>, Extension(user): Extension<User>) -> Result<Json<Value>> {
    blocking(move || {
        let db = connect(&app.auth)?;
        let name: String = db.query_row(
            "SELECT username FROM users WHERE id=? AND active=1",
            [user.id],
            |r| r.get(0),
        )?;
        Ok(Json(json!({"username":name})))
    })
    .await
}
async fn logout(State(app): State<App>, Extension(user): Extension<User>) -> Result<Response> {
    blocking(move || {
        connect(&app.auth)?.execute("DELETE FROM sessions WHERE token_hash=?", [user.session])?;
        Ok(cookies(json!({"ok":true}), "", "", 0))
    })
    .await
}

async fn local_only(State(addr): State<SocketAddr>, req: Request, next: Next) -> Result<Response> {
    let host = addr.to_string();
    let origin = format!("http://{addr}");
    let headers = req.headers();
    if headers.get(header::HOST).and_then(|v| v.to_str().ok()) != Some(host.as_str())
        || headers
            .get(header::ORIGIN)
            .is_some_and(|v| v.as_bytes() != origin.as_bytes())
        || (req.method() != Method::GET
            && req.method() != Method::HEAD
            && !headers.contains_key(header::ORIGIN))
    {
        return Err(ApiError::Forbidden);
    }
    let mut out = next.run(req).await;
    out.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    out.headers_mut().insert(header::CONTENT_SECURITY_POLICY,HeaderValue::from_static("default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"));
    Ok(out)
}
async fn page() -> Html<&'static str> {
    Html(include_str!("console.html"))
}

pub fn router(app: &App, addr: SocketAddr) -> Result<Router> {
    initialize(app)?;
    let account = Router::new()
        .route("/api/auth/me", get(me))
        .route("/api/auth/logout", post(logout))
        .route_layer(middleware::from_fn_with_state(app.clone(), auth::require))
        .route("/api/auth/status", get(status))
        .route("/api/auth/bootstrap", post(bootstrap))
        .route("/api/auth/login", post(login))
        .route("/", get(page))
        .route("/remote", get(page))
        .route(
            "/console.js",
            get(async || {
                (
                    [(header::CONTENT_TYPE, "text/javascript; charset=utf-8")],
                    include_str!("console.js"),
                )
            }),
        )
        .layer(DefaultBodyLimit::max(4096))
        .with_state(app.clone());
    Ok(crate::routes(app.clone())
        .merge(account)
        .layer(middleware::from_fn_with_state(addr, local_only)))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn lost_identity_store_cannot_be_bootstrapped_over_an_existing_run() {
        let root = tempfile::tempdir().unwrap();
        let app = App::new(root.path().into(), root.path().join("history")).unwrap();
        app.ledger
            .create(
                1,
                qc_market_data::Market {
                    source: "fixture".into(),
                    symbol: "BTC/USD".into(),
                    timeframe: "1m".into(),
                },
                Default::default(),
                false,
            )
            .unwrap();
        assert!(matches!(initialize(&app), Err(ApiError::Conflict)));
        assert!(!app.auth.exists());
    }
}
