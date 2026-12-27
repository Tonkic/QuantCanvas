//! Opt-in connectivity smoke test: no credentials or private API calls.
use qc_market_data::Market;
#[tokio::main]
async fn main() {
    let mut failed = false;
    for source in qc_feed::VENUES {
        let market = Market {
            source: source.into(),
            symbol: "BTC/USD".into(),
            timeframe: "1m".into(),
        };
        let (tx, mut rx) = tokio::sync::mpsc::channel(1);
        let stream = async {
            tokio::select! {
                res=qc_feed::quotes(&market,|q|{let _=tx.try_send(q);})=>res,
                q=rx.recv()=>q.map(|_|()).ok_or("closed"),
                _=tokio::time::sleep(std::time::Duration::from_secs(18))=>Err("timeout")
            }
        };
        let (candles, quotes) = tokio::join!(qc_feed::snapshot(&market), stream);
        println!(
            "{source}: candles={:?}, websocket={quotes:?}",
            candles.as_ref().map(|h| h.bars().len())
        );
        failed |= candles.is_err() || quotes.is_err();
    }
    if failed {
        std::process::exit(1);
    }
}
