import React, { useEffect, useState } from "react";
import { apiRequest, hasAnyRole, SetupStatus, UserInfo } from "../api/client";
import { AccessMatrixView } from "../features/AccessMatrixView";
import { AuthScreen } from "../features/AuthScreen";
import { ConnectMcpView } from "../features/ConnectMcpView";
import { MarketplaceView } from "../features/MarketplaceView";
import { MyAccessView } from "../features/MyAccessView";
import { ObservabilitySecurityView } from "../features/ObservabilitySecurityView";
import { OverviewView } from "../features/OverviewView";
import { RegistryView } from "../features/RegistryView";
import { ReleasesSourcesView } from "../features/ReleasesSourcesView";
import { UsersGroupsView } from "../features/UsersGroupsView";

export function App() {
  const [setup, setSetup] = useState<SetupStatus | null>(null);
  const [user, setUser] = useState<UserInfo | null>(null);
  const [env, setEnv] = useState("local");
  const [activeTab, setActiveTab] = useState("overview");
  const [loading, setLoading] = useState(true);

  async function bootstrapState() {
    setLoading(true);
    try {
      const st = await apiRequest<SetupStatus>("/api/v1/setup/status");
      setSetup(st);
      setEnv(st.env);
      if (st.setup_complete) {
        try {
          const me = await apiRequest<{ user: UserInfo; env: string }>("/api/v1/me");
          setUser(me.user);
          setEnv(me.env);
        } catch {
          setUser(null);
        }
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    bootstrapState();
  }, []);

  async function handleLogout() {
    await apiRequest("/api/v1/auth/logout", { method: "POST" });
    setUser(null);
  }

  if (loading || !setup) {
    return <div style={{ padding: 32 }}>Loading Governed Agent Skills Marketplace...</div>;
  }

  if (!user) {
    return <AuthScreen setup={setup} onAuthenticated={(u) => { setUser(u); setSetup({ ...setup, setup_complete: true }); }} />;
  }

  const navItems: Array<{ id: string; label: string; section: string; visible: boolean }> = [
    { id: "overview", label: "Overview", section: "Workspace", visible: true },
    { id: "marketplace", label: "Marketplace", section: "Workspace", visible: true },
    { id: "my-access", label: "My Access & Requests", section: "Workspace", visible: true },
    { id: "connect", label: "Connect MCP & Install", section: "Workspace", visible: true },
    {
      id: "identities",
      label: "Users & Groups",
      section: "Governance",
      visible: hasAnyRole(user, ["platform_owner", "access_admin", "security_admin", "auditor"]),
    },
    {
      id: "access",
      label: "Access Matrix & Simulator",
      section: "Governance",
      visible: hasAnyRole(user, ["platform_owner", "access_admin", "security_admin"]),
    },
    {
      id: "releases",
      label: "Source Sync & Releases",
      section: "Governance",
      visible: hasAnyRole(user, ["platform_owner", "security_admin", "publisher", "approver"]),
    },
    {
      id: "registry",
      label: "Tools & Plugins",
      section: "Governance",
      visible: hasAnyRole(user, ["platform_owner", "security_admin", "publisher"]),
    },
    {
      id: "observability",
      label: "Logs, Audit & Security",
      section: "Operations",
      visible: true,
    },
  ];

  const visibleNav = navItems.filter((n) => n.visible);
  const sections = Array.from(new Set(visibleNav.map((n) => n.section)));

  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Main navigation">
        <div className="brand">
          <div className="brand-title">Agent Skills</div>
          <div className="brand-sub">Governed Marketplace</div>
        </div>

        {sections.map((sec) => (
          <div key={sec}>
            <div className="nav-section">{sec}</div>
            {visibleNav
              .filter((n) => n.section === sec)
              .map((n) => (
                <button
                  key={n.id}
                  className={`nav-item ${activeTab === n.id ? "active" : ""}`}
                  onClick={() => setActiveTab(n.id)}
                >
                  {n.label}
                </button>
              ))}
          </div>
        ))}
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="row">
            <span className="env-pill">{env}</span>
            <span style={{ color: "var(--text-muted)", fontSize: 12 }}>
              Local Governed Control Plane · Default Deny Active
            </span>
          </div>
          <div className="row">
            <span style={{ fontSize: 13 }}>
              <strong>{user.display_name}</strong> ({user.roles.join(", ")})
            </span>
            <button className="btn btn-sm" onClick={handleLogout}>Sign Out</button>
          </div>
        </header>

        <main className="content">
          {activeTab === "overview" && <OverviewView onNavigate={setActiveTab} />}
          {activeTab === "marketplace" && <MarketplaceView user={user} />}
          {activeTab === "my-access" && <MyAccessView />}
          {activeTab === "connect" && <ConnectMcpView />}
          {activeTab === "identities" && <UsersGroupsView />}
          {activeTab === "access" && <AccessMatrixView />}
          {activeTab === "releases" && <ReleasesSourcesView />}
          {activeTab === "registry" && <RegistryView />}
          {activeTab === "observability" && <ObservabilitySecurityView user={user} />}
        </main>
      </div>
    </div>
  );
}
