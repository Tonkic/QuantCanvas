# CCXT Sandbox execution

QuantCanvas can send manually confirmed orders to CCXT testnet, sandbox, and demo environments. Live order submission is deliberately disabled. Paper Trading and Sandbox Execution use separate domain types and ledgers.

## Safety contract

- `settings_for(exchange, environment)` must explicitly report `sandbox=True` before an order can be prepared or reconciled.
- The request and first submission attempt are committed before `create_order()` is called.
- The idempotency key produces a stable client order ID. Reusing a key for different order details is rejected.
- A timeout, network failure, or unavailable exchange changes the order to `uncertain`. QuantCanvas never blindly retries it.
- Only explicit reconciliation may resolve an uncertain result. A miss leaves it uncertain and tells the operator not to resubmit.
- CCXT market metadata, symbol activity, precision, amount/price/cost limits, time-in-force, and reduce-only capability are checked before submission.
- Advanced parameters are rejected when support cannot be proven. They are never silently discarded.
- API responses and database error fields do not contain credentials, request URLs, signatures, or raw private exchange responses.
- Orders are scoped to the authenticated user. Administrators do not implicitly gain access to another user's broker ledger.

## Supported environments

The UI exposes only a saved credential whose environment is `testnet`, `demo`, or `sandbox`. Current special mappings are Binance Spot Testnet, Gate futures testnet, and OKX Demo Trading. Other installed CCXT exchanges appear when CCXT declares a sandbox URL and the credential uses the generic `sandbox` environment.

Environment selection in the browser is only a convenience filter. The server independently enforces the sandbox flag on every submit and reconcile request.

## Order lifecycle

```text
prepared -> open -> partially_filled -> filled
        |       \-> cancelled
        \-> rejected
        \-> uncertain --explicit reconciliation--> exchange status
                    \--not found/unavailable-----> uncertain
```

Exchange acknowledgement fields are normalized; a closed order without fill quantities is recorded as fully filled using the normalized requested quantity. Binance `newClientOrderId`, OKX `clOrdId`, Gate `text`, and the unified `clientOrderId` are recognized during reconciliation.

## Known limits

- This is a manual sandbox execution seam, not a long-running live bot coordinator.
- Stop-loss, take-profit, trailing, and attached/algo orders are not exposed yet because their CCXT feature contracts and exchange-specific reconciliation need dedicated implementations.
- Concurrent multi-process submissions share SQLite constraints but do not yet have a distributed coordinator.
- Hummingbot and vn.py remain separately managed runtimes; they are not allowed to bypass this sandbox gate.
