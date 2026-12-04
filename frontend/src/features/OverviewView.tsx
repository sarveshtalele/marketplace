import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";

interface SummaryResponse {
  env: string;
  viewer: string;
  kpis: {
    total_artifacts: number;
    published_skills: number;
    published_tools: number;
    active_users: number;
    pending_approvals: number;
    pending_access_requests: number;
    total_executions: number;
    denied_executions: number;
    failed_scans: number;
  };
}

export function OverviewView({ onNavigate }: { onNavigate: (tab: string) => void }) {
  const [data, setData] = useState<SummaryResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<SummaryResponse>("/api/v1/dashboard/summary")
      .then(setData)
      .catch((err) => setError(err.message));
  }, []);

  if (error) return <div className="alert-error">{error}</div>;
  if (!data) return <div className="card">Loading overview metrics...</div>;

  const k = data.kpis;
  const cards = [
    { label: "Total Catalogue Objects", value: k.total_artifacts, nav: "marketplace" },
    { label: "Published Skills", value: k.published_skills, nav: "marketplace" },
    { label: "Published Tools", value: k.published_tools, nav: "registry" },
    { label: "Active Users", value: k.active_users, nav: "identities" },
    { label: "Pending Approvals", value: k.pending_approvals, nav: "releases" },
    { label: "Pending Access Requests", value: k.pending_access_requests, nav: "access" },
    { label: "Total MCP Executions", value: k.total_executions, nav: "observability" },
    { label: "Denied Calls / Failed Scans", value: `${k.denied_executions} / ${k.failed_scans}`, nav: "observability" },
  ];

  return (
    <div>
      <div className="page-header">
        <h1>Overview</h1>
        <div className="row">
          <button className="btn" onClick={() => onNavigate("marketplace")}>Browse Marketplace</button>
          <button className="btn btn-primary" onClick={() => onNavigate("connect")}>Connect MCP / Install</button>
        </div>
      </div>

      <div className="grid-kpi">
        {cards.map((c) => (
          <div key={c.label} className="card" style={{ cursor: "pointer" }} onClick={() => onNavigate(c.nav)}>
            <div className="kpi-label">{c.label}</div>
            <div className="kpi-value">{c.value}</div>
          </div>
        ))}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Governance Posture</h3>
        <p style={{ color: "var(--text-muted)", marginBottom: 0 }}>
          All metrics above are derived directly from persisted marketplace revisions, policy grants, security scans, and
          MCP execution events in the active <strong>{data.env.toUpperCase()}</strong> database. Default-deny is active
          across every skill, tool, plugin, and MCP server.
        </p>
      </div>
    </div>
  );
}
