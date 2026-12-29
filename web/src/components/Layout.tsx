import { Database, FolderKanban, LogOut, Sparkles, House } from "lucide-react";
import type { ReactNode } from "react";
import { useAuth } from "react-oidc-context";
import { Link, NavLink } from "react-router";
import type { User } from "../api/client";

const NAV = [
  { to: "/", label: "Home", icon: House },
  { to: "/datasets", label: "Datasets", icon: Database },
  { to: "/workspaces", label: "Workspaces", icon: FolderKanban },
  { to: "/insights", label: "Insights", icon: Sparkles },
];

/** App shell: top bar (logo, account) over a sidebar (navigation) and the page. */
export function Layout({ user, children }: { user: User; children: ReactNode }) {
  const auth = useAuth();
  const name = auth.user?.profile.name ?? user.username;

  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand">
          <img src="/logo.png" alt="" width={28} height={28} />
          <span>Durango</span>
        </Link>

        <details className="account">
          <summary aria-label="Account menu">
            <span className="avatar">{name.charAt(0).toUpperCase()}</span>
          </summary>
          <div className="menu">
            <div className="menu-head">
              <strong>{name}</strong>
              <span className="muted small">{user.email}</span>
            </div>
            <button className="menu-item" onClick={() => void auth.signoutRedirect()}>
              <LogOut size={16} /> Sign out
            </button>
          </div>
        </details>
      </header>

      <nav className="sidebar">
        {NAV.map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} end={to === "/"} className="nav-item">
            <Icon size={18} strokeWidth={1.75} />
            {label}
          </NavLink>
        ))}
      </nav>

      <main className="content">{children}</main>
    </div>
  );
}
