use crate::{ApiError, App, Result, User, blocking};
use axum::{
    extract::{Request, State},
    http::{Method, header},
    middleware::Next,
    response::Response,
};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use sha2::{Digest, Sha256};
use std::path::Path;
use subtle::ConstantTimeEq;

pub fn digest(value: &str) -> String {
    format!("{:x}", Sha256::digest(value.as_bytes()))
}
fn open(path: &Path) -> Result<Connection> {
    Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(|_| ApiError::Storage)
}
/// A single read-only handle per tick. Never reuse authorization across ticks.
pub fn enabled_owners(
    path: &Path,
    ids: impl Iterator<Item = i64>,
) -> Result<std::collections::HashSet<i64>> {
    let db = open(path)?;
    let mut stmt = db
        .prepare("SELECT EXISTS(SELECT 1 FROM users WHERE id=? AND active=1)")
        .map_err(|_| ApiError::Storage)?;
    let mut active = std::collections::HashSet::new();
    for id in ids.collect::<std::collections::HashSet<_>>() {
        if stmt
            .query_row([id], |row| row.get::<_, bool>(0))
            .map_err(|_| ApiError::Storage)?
        {
            active.insert(id);
        }
    }
    Ok(active)
}
pub fn lookup(path: &Path, hash: &str) -> Result<User> {
    open(path)?
        .query_row(
            "SELECT s.user_id, s.csrf_hash FROM sessions s JOIN users u ON s.user_id=u.id
         WHERE s.token_hash=? AND u.active=1 AND julianday(s.expires_at)>julianday('now')",
            [hash],
            |r| {
                Ok(User {
                    id: r.get(0)?,
                    csrf: r.get(1)?,
                    session: hash.into(),
                })
            },
        )
        .optional()
        .map_err(|_| ApiError::Storage)?
        .ok_or(ApiError::Unauthorized)
}
pub fn valid(user: &User, token: &str) -> bool {
    !token.is_empty() && bool::from(digest(token).as_bytes().ct_eq(user.csrf.as_bytes()))
}
pub async fn require(State(state): State<App>, mut req: Request, next: Next) -> Result<Response> {
    let token = req
        .headers()
        .get(header::COOKIE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| {
            s.split(';')
                .find_map(|pair| pair.trim().strip_prefix("qc_session="))
        })
        .filter(|s| !s.is_empty())
        .ok_or(ApiError::Unauthorized)?;
    let hash = digest(token);
    let user = blocking(move || lookup(&state.auth, &hash)).await?;
    if req.method() != Method::GET && req.method() != Method::HEAD {
        let token = req
            .headers()
            .get("x-csrf-token")
            .and_then(|v| v.to_str().ok())
            .unwrap_or_default();
        if !valid(&user, token) {
            return Err(ApiError::Forbidden);
        }
    }
    req.extensions_mut().insert(user);
    let mut response = next.run(req).await;
    response.headers_mut().insert(
        header::CACHE_CONTROL,
        header::HeaderValue::from_static("no-store"),
    );
    Ok(response)
}
