import type { User } from "./types";

export type Page = "market" | "paper" | "sandbox" | "settings" | "system" | "admin";

export default function PageHeader({
  active,
  user,
  onNavigate,
  onLogout,
  status,
}: {
  active: Page;
  user: User;
  onNavigate: (page: Page) => void;
  onLogout: () => void;
  status?: React.ReactNode;
}) {
  const links: { page: Page; label: string; admin?: boolean }[] = [
    { page: "market", label: "市场与回测" },
    { page: "paper", label: "模拟交易" },
    { page: "sandbox", label: "Sandbox 执行" },
    { page: "settings", label: "设置" },
    { page: "system", label: "系统组件", admin: true },
    { page: "admin", label: "用户管理", admin: true },
  ];
  return (
    <header>
      <div className="brand"><span className="mark">Q</span>QuantCanvas</div>
      <nav>
        {links.filter((item) => !item.admin || user.role === "admin").map((item) => (
          <button
            type="button"
            className={item.page === active ? "active" : ""}
            aria-current={item.page === active ? "page" : undefined}
            key={item.page}
            onClick={() => onNavigate(item.page)}
          >{item.label}</button>
        ))}
      </nav>
      {status}
      <div className="account-menu"><span>{user.username} · {user.role === "admin" ? "管理员" : "用户"}</span><button className="ghost" type="button" onClick={onLogout}>退出</button></div>
    </header>
  );
}
