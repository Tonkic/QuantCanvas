import { useEffect, useMemo, useState } from "react";
import { brokerApi } from "./api";
import { authApi } from "./authApi";
import PageHeader, { type Page } from "./PageHeader";
import type {
  BrokerOrder,
  ExchangeCatalogueItem,
  ExchangeCredential,
  SubmitBrokerOrder,
  User,
} from "./types";

const sandboxEnvironment = (environment: string) =>
  ["testnet", "demo", "sandbox"].includes(environment);

function newIdempotencyKey() {
  return `qc-${Date.now().toString(36)}-${crypto.randomUUID().slice(0, 8)}`;
}

export default function SandboxBrokerPage({
  user,
  onNavigate,
  onLogout,
}: {
  user: User;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
}) {
  const [orders, setOrders] = useState<BrokerOrder[]>([]);
  const [credentials, setCredentials] = useState<ExchangeCredential[]>([]);
  const [catalogue, setCatalogue] = useState<ExchangeCatalogueItem[]>([]);
  const [exchange, setExchange] = useState("");
  const [symbol, setSymbol] = useState("BTC/USDT");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [orderType, setOrderType] = useState<"market" | "limit">("limit");
  const [quantity, setQuantity] = useState(0.001);
  const [limitPrice, setLimitPrice] = useState(50_000);
  const [timeInForce, setTimeInForce] = useState<"GTC" | "IOC" | "FOK">("GTC");
  const [reduceOnly, setReduceOnly] = useState(false);
  const [idempotencyKey, setIdempotencyKey] = useState(newIdempotencyKey);
  const [confirmation, setConfirmation] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const sandboxCredentials = useMemo(
    () => credentials.filter((item) => sandboxEnvironment(item.environment)),
    [credentials],
  );
  const selectedCredential = sandboxCredentials.find(
    (item) => item.exchange === exchange,
  );
  const selectedExchange = catalogue.find((item) => item.id === exchange);

  useEffect(() => {
    void Promise.all([
      brokerApi.orders(),
      authApi.exchanges(),
      authApi.exchangeCatalogue(),
    ])
      .then(([savedOrders, savedCredentials, available]) => {
        setOrders(savedOrders);
        setCredentials(savedCredentials);
        setCatalogue(available);
        const first = savedCredentials.find((item) =>
          sandboxEnvironment(item.environment),
        );
        if (first) setExchange(first.exchange);
      })
      .catch((reason: Error) => setError(reason.message));
  }, []);

  function replaceOrder(order: BrokerOrder) {
    setOrders((current) => {
      const exists = current.some((item) => item.id === order.id);
      return exists
        ? current.map((item) => (item.id === order.id ? order : item))
        : [order, ...current];
    });
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedCredential) return;
    setBusy(true);
    setMessage("");
    setError("");
    const payload: SubmitBrokerOrder = {
      idempotency_key: idempotencyKey,
      exchange,
      environment: selectedCredential.environment,
      symbol,
      side,
      quantity,
      order_type: orderType,
      limit_price: orderType === "limit" ? limitPrice : null,
      time_in_force: orderType === "limit" ? timeInForce : null,
      reduce_only: reduceOnly,
      confirmation: "SANDBOX",
    };
    try {
      const order = await brokerApi.submit(payload);
      replaceOrder(order);
      setMessage(`测试订单 ${order.id} 已记录，状态：${order.status}`);
      setIdempotencyKey(newIdempotencyKey());
      setConfirmation("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "测试订单提交失败");
    } finally {
      setBusy(false);
    }
  }

  async function reconcile(order: BrokerOrder) {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const reconciled = await brokerApi.reconcile(order.id);
      replaceOrder(reconciled);
      setMessage(`协调完成，订单仍以交易所查询结果为准：${reconciled.status}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "协调失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <PageHeader active="sandbox" user={user} onNavigate={onNavigate} onLogout={onLogout} />
      <section className="paper-page sandbox-page">
        <div className="page-title">
          <h1>CCXT Sandbox 订单执行</h1>
          <p>仅连接测试网或模拟盘。实盘下单在服务端硬关闭；网络超时不会自动重试，必须人工协调。</p>
        </div>
        <div className="sandbox-warning"><strong>测试环境</strong> 资产和成交均非真实；请勿粘贴实盘密钥。</div>
        {error && <div className="form-error">{error}</div>}
        {message && <div className="notice">{message}</div>}
        <div className="paper-layout sandbox-layout">
          <form className="paper-create" onSubmit={submit}>
            <h2>提交测试订单</h2>
            <label>交易所
              <select required value={exchange} onChange={(event) => setExchange(event.target.value)}>
                <option value="">请选择已配置的测试凭据</option>
                {sandboxCredentials.map((item) => {
                  const name = catalogue.find((entry) => entry.id === item.exchange)?.name ?? item.exchange;
                  return <option value={item.exchange} key={item.exchange}>{name} · {item.environment}</option>;
                })}
              </select>
            </label>
            {!sandboxCredentials.length && <p className="form-hint">请先在“设置”中保存 testnet、demo 或 sandbox 凭据。</p>}
            <label>交易对<input required value={symbol} onChange={(event) => setSymbol(event.target.value.toUpperCase())} /></label>
            <label>方向<select value={side} onChange={(event) => setSide(event.target.value as "buy" | "sell")}><option value="buy">买入</option><option value="sell">卖出</option></select></label>
            <label>订单类型<select value={orderType} onChange={(event) => setOrderType(event.target.value as "market" | "limit")}><option value="limit">限价</option><option value="market">市价</option></select></label>
            <label>数量<input required type="number" min="0" step="any" value={quantity} onChange={(event) => setQuantity(Number(event.target.value))} /></label>
            {orderType === "limit" && <>
              <label>限价<input required type="number" min="0" step="any" value={limitPrice} onChange={(event) => setLimitPrice(Number(event.target.value))} /></label>
              <label>有效方式<select value={timeInForce} onChange={(event) => setTimeInForce(event.target.value as "GTC" | "IOC" | "FOK")}><option>GTC</option><option>IOC</option><option>FOK</option></select></label>
            </>}
            <label className="checkbox-row"><input type="checkbox" checked={reduceOnly} onChange={(event) => setReduceOnly(event.target.checked)} /> 仅减仓（只适用于交易所声明支持的合约市场）</label>
            <label>幂等键<input required pattern="[A-Za-z0-9._:-]+" value={idempotencyKey} onChange={(event) => setIdempotencyKey(event.target.value)} /></label>
            <label>手工确认<input required placeholder="输入 SANDBOX" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} /></label>
            <small>{selectedExchange?.name ?? "未选择交易所"} · 后端会再次校验环境、精度、限额和能力。</small>
            <button className="primary" disabled={busy || !selectedCredential || confirmation !== "SANDBOX"}>仅向测试环境提交</button>
          </form>
          <section className="paper-console sandbox-console">
            <div className="sandbox-order-heading"><h2>测试订单账本</h2><span>{orders.length} 笔</span></div>
            <div className="sandbox-order-list">
              {orders.map((order) => <article className="sandbox-order" key={order.id}>
                <div className="sandbox-order-title">
                  <div><strong>{order.symbol}</strong><small>{order.exchange} · {order.environment} · {order.side} {order.order_type}</small></div>
                  <span className={`runtime-status ${order.status}`}>{order.status}</span>
                </div>
                <dl>
                  <div><dt>标准化数量</dt><dd>{order.quantity}</dd></div>
                  <div><dt>标准化价格</dt><dd>{order.limit_price ?? "市价"}</dd></div>
                  <div><dt>成交 / 剩余</dt><dd>{order.filled} / {order.remaining}</dd></div>
                  <div><dt>客户端订单号</dt><dd>{order.client_order_id}</dd></div>
                  <div><dt>交易所订单号</dt><dd>{order.exchange_order_id ?? "待协调"}</dd></div>
                  <div><dt>提交尝试</dt><dd>{order.attempts.length}</dd></div>
                </dl>
                {order.last_error && <div className="broker-error">{order.last_error}</div>}
                {order.status === "uncertain" && <button className="ghost" disabled={busy} onClick={() => void reconcile(order)}>向交易所协调，不重提</button>}
              </article>)}
              {!orders.length && <div className="empty-report">当前用户还没有测试订单。</div>}
            </div>
          </section>
        </div>
      </section>
    </main>
  );
}
