#[cfg(feature = "legacy-python")]
mod bridge;
mod chart;
mod drawings;
mod editor;
mod layers;
mod live;
mod panels;
mod workspace;
use qc_research::{Specification, StrategyId};

use eframe::egui;
use qc_market_data::History;
use qc_research::{Product, Replay, Side};
use std::{
    env, fs,
    path::{Path, PathBuf},
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

struct Study {
    history: Arc<History>,
    spec: Specification,
    python: Option<String>,
    replay: Replay,
}

impl std::ops::Deref for Study {
    type Target = Specification;
    fn deref(&self) -> &Specification {
        &self.spec
    }
}
impl Study {
    fn title(&self) -> &str {
        self.python.as_deref().unwrap_or_else(|| {
            qc_research::catalogue()
                .iter()
                .find(|d| d.id == self.spec.id)
                .unwrap()
                .name
        })
    }
    fn open(path: &Path, spec: Specification, python: Option<String>) -> Result<Self, String> {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|e| e.to_string())?;
        let history =
            qc_history_parquet::load(path, now.as_millis() as i64).map_err(|e| e.to_string())?;
        Self::run(Arc::new(history), spec, python)
    }
    fn run(
        history: Arc<History>,
        spec: Specification,
        python: Option<String>,
    ) -> Result<Self, String> {
        let spec = spec.normalized()?;
        let replay = match &python {
            #[cfg(feature = "legacy-python")]
            Some(id) => bridge::run(id, &history, spec)?,
            #[cfg(not(feature = "legacy-python"))]
            Some(_) => return Err("当前版本仅支持原生策略".into()),
            None => qc_research::run_spec(&history, spec)?,
        };
        Ok(Self {
            history,
            spec,
            python,
            replay,
        })
    }
}

fn history_root() -> PathBuf {
    env::var_os("QUANTCANVAS_HISTORY_DIR")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            env::var_os("QUANTCANVAS_DATA_DIR")
                .filter(|s| !s.is_empty())
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("data"))
                .join("history")
        })
}

fn discover(root: &Path) -> Vec<PathBuf> {
    let children = |dir: &Path, prefix: &str| -> Vec<PathBuf> {
        fs::read_dir(dir)
            .into_iter()
            .flatten()
            .flatten()
            .filter(|e| {
                e.file_name().to_string_lossy().starts_with(prefix)
                    && e.file_type().is_ok_and(|t| t.is_dir())
            })
            .map(|e| e.path())
            .collect()
    };
    let mut sources = children(root, "source=");
    sources.push(root.to_path_buf()); // Legacy v1 omits the source directory.
    let dirs = sources
        .iter()
        .flat_map(|d| children(d, "symbol="))
        .flat_map(|d| children(&d, "timeframe="));
    let mut files: Vec<_> = dirs
        .into_iter()
        .map(|d| d.join("bars.parquet"))
        .filter(|p| p.is_file())
        .collect();
    files.sort();
    files
}

fn save_recent(args: Vec<String>) -> Result<usize, String> {
    let [source, symbol, timeframe] = args.as_slice() else {
        return Err("--save-recent kraken BTC/USD 1m".into());
    };
    let market = qc_market_data::Market {
        source: source.clone(),
        symbol: symbol.clone(),
        timeframe: timeframe.clone(),
    };
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    let history = runtime.block_on(qc_feed::snapshot(&market))?;
    qc_history_parquet::save_recent(&history_root(), &history, qc_feed::now())
        .map_err(|e| e.to_string())
}

fn main() -> eframe::Result {
    let mut args = env::args_os().skip(1);
    let first = args.next();
    if first.as_deref() == Some(std::ffi::OsStr::new("--indicators")) {
        println!("{}", serde_json::json!(qc_indicators::studies::catalogue()));
        return Ok(());
    }
    if first.as_deref() == Some(std::ffi::OsStr::new("--indicator")) {
        let Some((id, path)) = args
            .next()
            .and_then(|v| v.into_string().ok())
            .zip(args.next())
        else {
            eprintln!("--indicator ID <bars.parquet>");
            std::process::exit(2)
        };
        let history =
            qc_history_parquet::load(Path::new(&path), qc_feed::now()).unwrap_or_else(|e| {
                eprintln!("{e}");
                std::process::exit(1)
            });
        let lines = qc_indicators::studies::calculate(&id, history.bars()).unwrap_or_else(|e| {
            eprintln!("{e}");
            std::process::exit(2)
        });
        serde_json::to_writer(std::io::stdout().lock(), &lines).expect("indicator output");
        return Ok(());
    }
    if first.as_deref() == Some(std::ffi::OsStr::new("--strategies")) {
        println!("{}", serde_json::json!(qc_research::directory()));
        return Ok(());
    }
    if first.as_deref() == Some(std::ffi::OsStr::new("--cmc")) {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("network runtime");
        match runtime.block_on(qc_feed::sentiment()) {
            Ok(v) => println!("{}", serde_json::json!(v)),
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1)
            }
        }
        return Ok(());
    }
    if first.as_deref() == Some(std::ffi::OsStr::new("--save-recent")) {
        match save_recent(env::args().skip(2).collect()) {
            Ok(n) => println!("added={n}"),
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1);
            }
        }
        return Ok(());
    }
    if first.as_deref() == Some(std::ffi::OsStr::new("--check")) {
        let Some(path) = args.next() else {
            eprintln!("--check <bars.parquet>");
            std::process::exit(2)
        };
        let mut spec = Specification::default();
        let mut annotations = false;
        let mut python = None;
        let mut trades = false;
        for option in args {
            if option == "--perpetual" {
                spec.model.product = Product::perpetual();
            } else if option == "--annotations" {
                annotations = true;
            } else if let Some(path) = option.to_str().and_then(|s| s.strip_prefix("--spec=")) {
                spec = fs::read(path)
                    .ok()
                    .and_then(|raw| serde_json::from_slice(&raw).ok())
                    .unwrap_or_else(|| {
                        eprintln!("invalid strategy specification file");
                        std::process::exit(2)
                    });
            } else if let Some(id) = option.to_str().and_then(|s| s.strip_prefix("--strategy=")) {
                spec.id = serde_json::from_value(serde_json::Value::String(id.into()))
                    .unwrap_or_else(|_| {
                        eprintln!("unknown native strategy");
                        std::process::exit(2)
                    });
            } else if let Some(id) = option.to_str().and_then(|s| s.strip_prefix("--python=")) {
                if !cfg!(feature = "legacy-python") {
                    eprintln!("Use --strategy=ID for native strategies");
                    std::process::exit(2);
                }
                python = Some(id.to_owned());
            } else if option == "--trades" {
                trades = true;
            } else {
                eprintln!("--check <bars.parquet> [--strategy=ID] [--perpetual] [--trades]");
                std::process::exit(2);
            }
        }
        match Study::open(Path::new(&path), spec, python) {
            Ok(s) => {
                let r = &s.replay;
                println!(
                    "bars={} gaps={} fills={} equity={:.10} fees={:.10} drawdown={:.10} funding={:.10} liquidations={} quantity={:.10} cash={:.10} average={:.10}",
                    s.history.bars().len(),
                    s.history.gaps(),
                    r.fills.len(),
                    r.equity,
                    r.fees,
                    r.max_drawdown,
                    r.funding,
                    r.liquidations,
                    r.quantity,
                    r.cash,
                    r.average_price
                );
                if annotations {
                    println!("{}", serde_json::json!(r.marks));
                }
                if trades {
                    for fill in &r.fills {
                        let side = if fill.side == Side::Buy {
                            "buy"
                        } else {
                            "sell"
                        };
                        println!(
                            "{},{},{},{},{},{:?}",
                            s.history.bars()[fill.index].open_ms,
                            side,
                            fill.price,
                            fill.quantity,
                            fill.fee,
                            fill.reason
                        );
                    }
                }
            }
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1)
            }
        }
        return Ok(());
    }
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1280., 790.])
            .with_min_inner_size([880., 540.]),
        ..Default::default()
    };
    eframe::run_native(
        "QuantCanvas | Research",
        options,
        Box::new(move |cc| {
            Ok(Box::new(workspace::Workspace::new(
                &cc.egui_ctx,
                first.map(PathBuf::from),
            )))
        }),
    )
}
