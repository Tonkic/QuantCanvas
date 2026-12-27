//! Explicit, local, one-shot Python compatibility adapter. No shell or plugin loading.
use qc_market_data::History;
use qc_research::{Fill, Reason, Replay, Side, Specification};
use serde::Deserialize;
use std::io::{BufWriter, Write};
use std::process::{Command, Stdio};

fn worker() -> Command {
    let mut command = Command::new(if cfg!(windows) {
        ".venv/Scripts/python.exe"
    } else {
        ".venv/bin/python"
    });
    command
        .args(["-I", "-B", "-m", "quantcanvas.native_worker"])
        .env_remove("QUANTCANVAS_MASTER_KEY")
        .stderr(Stdio::null());
    command
}
#[derive(Deserialize)]
pub struct Legacy {
    pub id: String,
    pub name: String,
    pub capabilities: Vec<String>,
}
pub fn catalogue() -> Result<Vec<Legacy>, String> {
    let output = worker()
        .arg("catalogue")
        .output()
        .map_err(|e| e.to_string())?;
    serde_json::from_slice(&output.stdout)
        .map_err(|_| "无法加载内置策略，请在项目目录运行 uv sync --frozen".into())
}
#[derive(Deserialize)]
struct Response {
    fills: Vec<(usize, String, f64, f64, f64, String)>,
    equity: f64,
    fees: f64,
    funding: f64,
    max_drawdown: f64,
    liquidations: usize,
    quantity: f64,
    cash: f64,
    average_price: f64,
}
fn send(
    pipe: std::process::ChildStdin,
    id: &str,
    h: &History,
    s: Specification,
) -> std::io::Result<()> {
    let mut writer = BufWriter::new(pipe);
    let header = serde_json::json!({"market":h.market(),"spec":s,"id":id}).to_string();
    write!(writer, "{},\"bars\":[", &header[..header.len() - 1])?;
    for (i, b) in h.bars().iter().enumerate() {
        if i > 0 {
            writer.write_all(b",")?;
        }
        serde_json::to_writer(
            &mut writer,
            &(b.open_ms, b.open, b.high, b.low, b.close, b.volume),
        )?;
    }
    writer.write_all(b"]}")?;
    writer.flush()
}
pub fn run(id: &str, h: &History, s: Specification) -> Result<Replay, String> {
    if h.bars().len() > 200_000 {
        return Err("Python 兼容模式仅支持 20 万根以内，请在 Web 选择更短区间".into());
    }
    let mut child = worker()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| e.to_string())?;
    let sent = send(child.stdin.take().unwrap(), id, h, s);
    let output = child.wait_with_output().map_err(|e| e.to_string())?;
    if !output.status.success() || sent.is_err() {
        return Err("Python 策略运行失败，请检查周期、执行模型与项目虚拟环境".into());
    }
    let result: Response = serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())?;
    let mut fills = Vec::with_capacity(result.fills.len());
    for (index, side, price, quantity, fee, label) in result.fills {
        if index >= h.bars().len() {
            return Err("invalid fill index".into());
        }
        let side = match side.as_str() {
            "buy" => Side::Buy,
            "sell" => Side::Sell,
            _ => return Err("invalid fill side".into()),
        };
        let reason = match label.as_str() {
            "liquidation" => Reason::Liquidation,
            "strategy reversal" => Reason::Reversal,
            "stop_loss_gap" => Reason::StopGap,
            "take_profit_gap" => Reason::ProfitGap,
            "stop_loss" | "stop_loss_same_bar" => Reason::Stop,
            "take_profit" => Reason::Profit,
            _ => Reason::Strategy,
        };
        fills.push(Fill {
            index,
            side,
            price,
            quantity,
            fee,
            reason,
        });
    }
    Ok(Replay {
        fills,
        equity: result.equity,
        max_drawdown: result.max_drawdown,
        fees: result.fees,
        funding: result.funding,
        liquidations: result.liquidations,
        quantity: result.quantity,
        cash: result.cash,
        average_price: result.average_price,
        marks: vec![],
        fast: vec![],
        slow: vec![],
    })
}
