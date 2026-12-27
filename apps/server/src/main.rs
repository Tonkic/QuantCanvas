mod auth;
mod market;
mod paper;
mod standalone;
use axum::{
    Json, Router,
    extract::DefaultBodyLimit,
    http::StatusCode,
    middleware,
    response::{IntoResponse, Response},
    routing::{get, post},
};
use qc_paper::Ledger;
use serde_json::json;
use std::{env, path::PathBuf, sync::Arc};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

#[derive(Clone)]
struct User {
    id: i64,
    csrf: String,
    session: String,
}
#[derive(Clone)]
struct App {
    auth: PathBuf,
    history: PathBuf,
    ledger: Ledger,
    slots: Arc<Semaphore>,
    streams: Arc<Semaphore>,
}
impl App {
    fn slot(&self) -> Result<OwnedSemaphorePermit> {
        self.slots
            .clone()
            .try_acquire_owned()
            .map_err(|_| ApiError::Busy)
    }
    fn new(data: PathBuf, history: PathBuf) -> Result<Self> {
        std::fs::create_dir_all(&data).map_err(|_| ApiError::Storage)?;
        let ledger = Ledger::open(&data.join("native-paper.db"))?;
        Ok(Self {
            auth: data.join("quantcanvas.db"),
            history,
            ledger,
            slots: Arc::new(Semaphore::new(2)),
            streams: Arc::new(Semaphore::new(16)),
        })
    }
}
#[derive(Debug)]
enum ApiError {
    Unauthorized,
    Forbidden,
    Missing,
    Conflict,
    Invalid,
    Busy,
    Storage,
    Upstream,
    Gap,
    Stopped,
    Version,
}
impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let status = match self {
            Self::Unauthorized => StatusCode::UNAUTHORIZED,
            Self::Forbidden => StatusCode::FORBIDDEN,
            Self::Missing => StatusCode::NOT_FOUND,
            Self::Conflict | Self::Gap | Self::Stopped | Self::Version => StatusCode::CONFLICT,
            Self::Invalid => StatusCode::UNPROCESSABLE_ENTITY,
            Self::Busy => StatusCode::TOO_MANY_REQUESTS,
            Self::Storage => StatusCode::SERVICE_UNAVAILABLE,
            Self::Upstream => StatusCode::BAD_GATEWAY,
        };
        (status, Json(json!({"detail":format!("{self:?}")}))).into_response()
    }
}
type Result<T> = std::result::Result<T, ApiError>;
async fn blocking<T: Send + 'static>(f: impl FnOnce() -> Result<T> + Send + 'static) -> Result<T> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|_| ApiError::Storage)?
}
fn routes(app: App) -> Router {
    let native = Router::new()
        .route("/strategies", get(async || Json(qc_research::directory())))
        .route("/history", get(market::bars))
        .route("/backtest", post(market::backtest))
        .route("/snapshot", get(market::snapshot))
        .route("/quotes", get(market::stream))
        .merge(paper::routes())
        .route_layer(middleware::from_fn_with_state(app.clone(), auth::require))
        .route(
            "/health",
            get(async || Json(json!({"status":"ok","live_orders":false}))),
        )
        .layer(DefaultBodyLimit::max(2_000_000))
        .with_state(app);
    Router::new().nest("/api/native", native)
}
#[tokio::main]
async fn main() -> std::io::Result<()> {
    let mut local = false;
    let mut browser = false;
    for arg in env::args().skip(1) {
        match arg.as_str() {
            "--standalone" => local = true,
            "--open" => browser = true,
            _ => return Err(std::io::Error::other("expected --standalone [--open]")),
        }
    }
    if browser && !local {
        return Err(std::io::Error::other("--open requires --standalone"));
    }
    let data = env::var_os("QUANTCANVAS_DATA_DIR")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| "data".into());
    let history = env::var_os("QUANTCANVAS_HISTORY_DIR")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| data.join("history"));
    let port = env::var("QUANTCANVAS_NATIVE_PORT")
        .unwrap_or_else(|_| "8010".into())
        .parse::<u16>()
        .map_err(std::io::Error::other)?;
    let listener = tokio::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, port)).await?;
    let app =
        App::new(data, history).map_err(|_| std::io::Error::other("cannot open native ledger"))?;
    let addr = listener.local_addr()?;
    let router = if local {
        standalone::router(&app, addr).map_err(|_| {
            std::io::Error::other(
                "Cannot initialize accounts. Restore the matching user database and ledger.",
            )
        })?
    } else {
        routes(app.clone())
    };
    tokio::spawn(paper::scheduler(app));
    println!("QuantCanvas Native {addr}");
    if local {
        let url = format!("http://{addr}/remote");
        println!("Local Paper console: {url}");
        #[cfg(windows)]
        if browser {
            let _ = std::process::Command::new("explorer.exe").arg(&url).spawn();
        }
    }
    axum::serve(listener, router)
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await
}
