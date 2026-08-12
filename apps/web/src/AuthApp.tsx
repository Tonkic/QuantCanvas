import { useEffect, useState } from "react";
import MarketWorkspace from "./App";
import PaperPage from "./PaperPage";
import PageHeader, { type Page } from "./PageHeader";
import SandboxBrokerPage from "./SandboxBrokerPage";
import SystemPage from "./SystemPage";
import { authApi } from "./authApi";
import type {
  ExchangeBalance,
  ExchangeCatalogueItem,
  ExchangeCredential,
  PaperDraft,
  User,
} from "./types";

export default function AuthApp() {
  const [user, setUser] = useState<User | null>(null);
  const [setup, setSetup] = useState<boolean | null>(null);
  const [page, setPage] = useState<Page>("market");
  const [paperDraft, setPaperDraft] = useState<PaperDraft | null>(null);

  useEffect(() => {
    authApi
      .status()
      .then(async ({ setup_required }) => {
        setSetup(setup_required);
        if (!setup_required) {
          try {
            setUser(await authApi.me());
          } catch {
            setUser(null);
          }
        }
      })
      .catch(() => setSetup(false));
  }, []);

  async function logout() {
    await authApi.logout();
    setUser(null);
    setPage("market");
  }

  if (setup === null)
    return (
      <div className="auth-screen">
        <div className="auth-card">正在初始化账号系统…</div>
      </div>
    );
  if (!user)
    return (
      <LoginPage
        setup={setup}
        onSetup={() => setSetup(false)}
        onLogin={setUser}
      />
    );
  if (page === "paper")
    return (
      <PaperPage
        user={user}
        draft={paperDraft}
        onDraftConsumed={() => setPaperDraft(null)}
        onNavigate={setPage}
        onLogout={logout}
      />
    );
  if (page === "sandbox")
    return <SandboxBrokerPage user={user} onNavigate={setPage} onLogout={logout} />;
  if (page === "settings")
    return <SettingsPage user={user} onNavigate={setPage} onLogout={logout} />;
  if (page === "system" && user.role === "admin")
    return <SystemPage user={user} onNavigate={setPage} onLogout={logout} />;
  if (page === "admin" && user.role === "admin")
    return <AdminPage user={user} onNavigate={setPage} onLogout={logout} />;
  return (
    <MarketWorkspace
      user={user}
      onNavigate={setPage}
      onOpenPaper={(draft) => {
        setPaperDraft(draft);
        setPage("paper");
      }}
      onLogout={logout}
    />
  );
}

function LoginPage({
  setup,
  onSetup,
  onLogin,
}: {
  setup: boolean;
  onSetup: () => void;
  onLogin: (user: User) => void;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (setup) {
        await authApi.bootstrap(username, password);
        onSetup();
      }
      const result = await authApi.login(username, password);
      onLogin(result.user);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-screen">
      <form className="auth-card" onSubmit={submit}>
        <div className="auth-logo">
          <span className="mark">Q</span>
          <strong>QuantCanvas</strong>
        </div>
        <h1>{setup ? "创建首个管理员" : "登录"}</h1>
        <p>
          {setup
            ? "这是一次性初始化。系统没有默认密码。"
            : "登录后访问市场、回测与个人交易所设置。"}
        </p>
        <label>
          用户名
          <input
            autoFocus
            required
            minLength={3}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        </label>
        <label>
          密码
          <input
            required
            type="password"
            minLength={10}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {error && <div className="form-error">{error}</div>}
        <button className="primary" disabled={busy}>
          {busy ? "处理中…" : setup ? "创建管理员并登录" : "登录"}
        </button>
      </form>
    </div>
  );
}

function SettingsPage({
  user,
  onNavigate,
  onLogout,
}: {
  user: User;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
}) {
  const [items, setItems] = useState<ExchangeCredential[]>([]);
  const [catalogue, setCatalogue] = useState<ExchangeCatalogueItem[]>([]);
  const [selected, setSelected] = useState("binance");
  const [search, setSearch] = useState("");
  const [message, setMessage] = useState("");
  const load = async () => {
    try {
      const [saved, available] = await Promise.all([
        authApi.exchanges(),
        authApi.exchangeCatalogue(),
      ]);
      setItems(saved);
      setCatalogue(available);
      setMessage("");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "读取交易所设置失败");
    }
  };
  useEffect(() => {
    void load();
  }, []);
  const configured = items
    .map((item) => catalogue.find((exchange) => exchange.id === item.exchange))
    .filter(Boolean) as ExchangeCatalogueItem[];
  const available = catalogue.filter((exchange) =>
    `${exchange.name} ${exchange.id} ${exchange.countries.join(" ")}`
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const current = catalogue.find((exchange) => exchange.id === selected);
  const configuredOthers = configured.filter(
    (exchange) => exchange.id !== current?.id,
  );
  useEffect(() => {
    if (
      available.length &&
      !available.some((exchange) => exchange.id === selected)
    )
      setSelected(available[0].id);
  }, [available, selected]);
  return (
    <main>
      <PageHeader active="settings" user={user} onNavigate={onNavigate} onLogout={onLogout} />
      <section className="settings-page">
        <div className="page-title">
          <h1>CCXT 交易所 API 设置</h1>
          <p>
            支持当前 CCXT
            安装中的全部交易所；凭据在服务端整体加密，页面和管理员不能读回。
          </p>
        </div>
        {message && <div className="notice">{message}</div>}
        <div className="exchange-picker">
          <input
            placeholder="搜索交易所名称、ID 或国家/地区"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          <select
            value={selected}
            onChange={(event) => setSelected(event.target.value)}
          >
            {available.map((exchange) => (
              <option value={exchange.id} key={exchange.id}>
                {exchange.name} · {exchange.id}
              </option>
            ))}
          </select>
          <small>
            CCXT {catalogue.length} 家 · 已配置 {items.length} 家
          </small>
        </div>
        {current && (
          <div className="selected-exchange">
            <ExchangeCard
              exchange={current}
              item={items.find((item) => item.exchange === current.id)}
              onChanged={load}
            />
          </div>
        )}
        {configuredOthers.length > 0 && (
          <>
            <h2 className="section-title">已配置交易所</h2>
            <div className="exchange-grid">
              {configuredOthers.map((exchange) => (
                <ExchangeCard
                  key={exchange.id}
                  exchange={exchange}
                  item={items.find((item) => item.exchange === exchange.id)}
                  onChanged={load}
                />
              ))}
            </div>
          </>
        )}
        <div className="security-note">
          <strong>安全建议</strong>
          <ul>
            <li>只授予读取和现货交易权限，不要启用提现权限。</li>
            <li>配置服务器固定 IP 白名单。</li>
            <li>先验证只读连接；当前版本不会发送真实订单。</li>
          </ul>
        </div>
      </section>
    </main>
  );
}

function ExchangeCard({
  exchange,
  item,
  onChanged,
}: {
  exchange: ExchangeCatalogueItem;
  item?: ExchangeCredential;
  onChanged: () => Promise<void>;
}) {
  const defaultEnvironment = exchange.environments[0]?.id ?? "live";
  const [environment, setEnvironment] = useState(defaultEnvironment);
  const [credentials, setCredentials] = useState<Record<string, string>>({});
  const [balances, setBalances] = useState<ExchangeBalance[]>([]);
  const [balancesLoaded, setBalancesLoaded] = useState(false);
  const [status, setStatus] = useState("");
  const [busyAction, setBusyAction] = useState<"save" | "verify" | "balances" | "remove" | null>(null);
  useEffect(() => {
    setEnvironment(defaultEnvironment);
    setCredentials({});
    setBalances([]);
    setBalancesLoaded(false);
    setStatus("");
  }, [exchange.id, defaultEnvironment]);
  useEffect(() => {
    if (item?.environment) setEnvironment(item.environment);
  }, [item?.environment]);
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (busyAction) return;
    setBusyAction("save");
    setStatus("正在保存…");
    try {
      await authApi.saveExchange(exchange.id, environment, credentials);
      setCredentials({});
      setBalances([]);
      setBalancesLoaded(false);
      setStatus("已加密保存");
      await onChanged();
    } catch (reason) {
      setStatus(reason instanceof Error ? reason.message : "保存失败");
    } finally {
      setBusyAction(null);
    }
  }
  async function verify() {
    if (busyAction) return;
    setBusyAction("verify");
    setStatus("正在连接交易所…");
    try {
      const result = await authApi.verifyExchange(exchange.id);
      setStatus(result.message);
    } catch (reason) {
      setStatus(reason instanceof Error ? reason.message : "验证失败");
    } finally {
      setBusyAction(null);
      await onChanged();
    }
  }
  async function readBalances() {
    if (busyAction) return;
    setBusyAction("balances");
    setStatus("正在读取余额…");
    try {
      const result = await authApi.exchangeBalances(exchange.id);
      setBalances(result.balances);
      setBalancesLoaded(true);
      setStatus(`读取到 ${result.balances.length} 个非零资产`);
    } catch (reason) {
      setBalancesLoaded(false);
      setStatus(reason instanceof Error ? reason.message : "读取失败");
    } finally {
      setBusyAction(null);
    }
  }
  async function remove() {
    if (!confirm("删除该交易所凭据？")) return;
    if (busyAction) return;
    setBusyAction("remove");
    try {
      await authApi.deleteExchange(exchange.id);
      setBalances([]);
      setBalancesLoaded(false);
      setStatus("已删除");
      await onChanged();
    } catch (reason) {
      setStatus(reason instanceof Error ? reason.message : "删除失败");
    } finally {
      setBusyAction(null);
    }
  }
  return (
    <form className="exchange-card" onSubmit={save} aria-busy={busyAction !== null}>
      <div className="exchange-head">
        <div>
          <h2>{exchange.name}</h2>
          <small>
            {exchange.id}
            {exchange.countries.length
              ? ` · ${exchange.countries.join("/")}`
              : ""}
          </small>
        </div>
        <span className={`badge ${item?.verification_status ?? ""}`}>
          {item?.verification_status === "verified"
            ? "已验证"
            : item
              ? "未验证"
              : "未配置"}
        </span>
      </div>
      {item && (
        <div className="credential-meta">
          <b>{item.api_key_hint}</b>
          <small>
            {item.environment} · 更新{" "}
            {new Date(item.updated_at).toLocaleString("zh-CN")}
          </small>
        </div>
      )}
      <label>
        环境
        <select
          disabled={busyAction !== null}
          value={environment}
          onChange={(event) => setEnvironment(event.target.value)}
        >
          {exchange.environments.map((entry) => (
            <option value={entry.id} key={entry.id}>
              {entry.label}
            </option>
          ))}
        </select>
      </label>
      {exchange.credentials.map((field) => (
        <label key={field.name}>
          {field.label}
          <input
            required
            disabled={busyAction !== null}
            type={field.secret ? "password" : "text"}
            value={credentials[field.name] ?? ""}
            onChange={(event) =>
              setCredentials((current) => ({
                ...current,
                [field.name]: event.target.value,
              }))
            }
            autoComplete="new-password"
          />
        </label>
      ))}
      <div className="card-actions">
        <button className="primary" disabled={busyAction !== null}>
          {busyAction === "save" ? "保存中…" : "保存/替换"}
        </button>
        {item && (
          <>
            <button type="button" className="ghost" disabled={busyAction !== null} onClick={verify}>
              {busyAction === "verify" ? "验证中…" : "验证连接"}
            </button>
            <button type="button" className="ghost" disabled={busyAction !== null} onClick={readBalances}>
              {busyAction === "balances" ? "读取中…" : "读取余额"}
            </button>
            <button type="button" className="danger" disabled={busyAction !== null} onClick={remove}>
              {busyAction === "remove" ? "删除中…" : "删除"}
            </button>
          </>
        )}
      </div>
      {balances.length > 0 && (
        <div className="balance-list">
          {balances.map((balance) => (
            <div key={balance.asset}>
              <b>{balance.asset}</b>
              <span>{balance.total.toFixed(8)}</span>
              <small>
                可用 {balance.free.toFixed(8)} · 锁定{" "}
                {balance.locked.toFixed(8)}
              </small>
            </div>
          ))}
        </div>
      )}
      {balancesLoaded && balances.length === 0 && (
        <div className="empty-balances">账户没有非零资产</div>
      )}
      <small className="card-status">
        {status ||
          item?.verification_message ||
          (exchange.supports_balances
            ? "保存后使用 CCXT 只读账户接口验证，不会下单。"
            : "该 CCXT 交易所未声明余额读取能力。")}
      </small>
    </form>
  );
}

function AdminPage({
  user,
  onNavigate,
  onLogout,
}: {
  user: User;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
}) {
  const [users, setUsers] = useState<User[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<User["role"]>("user");
  const [error, setError] = useState("");
  const load = () =>
    authApi
      .users()
      .then(setUsers)
      .catch((reason: Error) => setError(reason.message));
  useEffect(() => {
    void load();
  }, []);
  async function create(event: React.FormEvent) {
    event.preventDefault();
    try {
      await authApi.createUser(username, password, role);
      setUsername("");
      setPassword("");
      load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "创建失败");
    }
  }
  return (
    <main>
      <PageHeader active="admin" user={user} onNavigate={onNavigate} onLogout={onLogout} />
      <section className="settings-page">
        <div className="page-title">
          <h1>用户管理</h1>
          <p>
            管理员可以创建账号、调整角色和停用用户，但不能查看用户的交易所密钥。
          </p>
        </div>
        {error && <div className="form-error">{error}</div>}
        <form className="create-user" onSubmit={create}>
          <input
            placeholder="用户名"
            required
            minLength={3}
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          <input
            placeholder="初始密码（至少10位）"
            required
            type="password"
            minLength={10}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as User["role"])}
          >
            <option value="user">普通用户</option>
            <option value="admin">管理员</option>
          </select>
          <button className="primary">创建用户</button>
        </form>
        <div className="users-table">
          <table>
            <thead>
              <tr>
                <th>用户</th>
                <th>角色</th>
                <th>状态</th>
                <th>创建时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {users.map((item) => (
                <tr key={item.id}>
                  <td>{item.username}</td>
                  <td>
                    <select
                      value={item.role}
                      disabled={item.id === user.id}
                      onChange={async (e) => {
                        await authApi.updateUser(item.id, {
                          role: e.target.value as User["role"],
                        });
                        load();
                      }}
                    >
                      <option value="user">普通用户</option>
                      <option value="admin">管理员</option>
                    </select>
                  </td>
                  <td>{item.active ? "启用" : "停用"}</td>
                  <td>{new Date(item.created_at).toLocaleString("zh-CN")}</td>
                  <td>
                    <button
                      className="ghost"
                      type="button"
                      aria-pressed={item.active}
                      disabled={item.id === user.id}
                      onClick={async () => {
                        await authApi.updateUser(item.id, {
                          active: !item.active,
                        });
                        load();
                      }}
                    >
                      {item.active ? "停用" : "启用"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </main>
  );
}
