import React, { useEffect, useState } from "react";
import { apiRequest, hasAnyRole, UserInfo } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface ExecEvent {
  event_id: string;
  subject_id: string;
  tool_id: string;
  policy_decision: string;
  policy_reason: string;
  outcome: string;
  duration_ms: number;
  trace_id: string;
  started_at: string;
}

interface AuditEvent {
  event_id: string;
  actor_id: string;
  actor_role: string;
  action: string;
  target_type: string;
  target_id: string;
  reason: string;
  created_at: string;
}

interface ScanRow {
  id: string;
  artifact_id: string;
  result: string;
  findings_count: number;
  input_digest: string;
  created_at: string;
}

export function ObservabilitySecurityView({ user }: { user: UserInfo }) {
  const [subTab, setSubTab] = useState<"executions" | "audit" | "security" | "settings">("executions");
  const [execs, setExecs] = useState<ExecEvent[]>([]);
  const [audits, setAudits] = useState<AuditEvent[]>([]);
  const [scans, setScans] = useState<ScanRow[]>([]);
  const [settingsData, setSettingsData] = useState<{ env: string; remote_mcp_url: string; settings: Record<string, unknown> } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setError(null);
    try {
      const e = await apiRequest<{ events: ExecEvent[] }>("/api/v1/admin/logs/executions");
      setExecs(e.events);
      if (hasAnyRole(user, ["platform_owner", "security_admin", "auditor", "approver"])) {
        const [a, s, st] = await Promise.all([
          apiRequest<{ events: AuditEvent[] }>("/api/v1/admin/audit"),
          apiRequest<{ scans: ScanRow[] }>("/api/v1/admin/security/scans"),
          apiRequest<typeof settingsData>("/api/v1/admin/settings"),
        ]);
        setAudits(a.events);
        setScans(s.scans);
        setSettingsData(st);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load logs");
    }
  }

  useEffect(() => { load(); }, []);

  async function toggleSwitch(key: string, currentVal: boolean) {
    const reason = window.prompt(`Reason to set ${key} = ${!currentVal}:`);
    if (!reason) return;
    await apiRequest("/api/v1/admin/settings/kill-switches", {
      method: "POST",
      body: JSON.stringify({ key, enabled: !currentVal, reason }),
    });
    await load();
  }

  return (
    <div>
      <div className="page-header"><h1>Observability, Security & Settings</h1></div>
      {error && <div className="alert-error">{error}</div>}

      <div className="tabs">
        <button className={`tab-btn ${subTab === "executions" ? "active" : ""}`} onClick={() => setSubTab("executions")}>MCP Execution Logs</button>
        <button className={`tab-btn ${subTab === "audit" ? "active" : ""}`} onClick={() => setSubTab("audit")}>Governance Audit</button>
        <button className={`tab-btn ${subTab === "security" ? "active" : ""}`} onClick={() => setSubTab("security")}>Security Center</button>
        <button className={`tab-btn ${subTab === "settings" ? "active" : ""}`} onClick={() => setSubTab("settings")}>Kill Switches & Settings</button>
      </div>

      {subTab === "executions" && (
        <div className="card" style={{ overflowX: "auto" }}>
          <table>
            <thead><tr><th>Time</th><th>Tool</th><th>Decision</th><th>Outcome</th><th>Duration</th><th>Trace ID</th></tr></thead>
            <tbody>
              {execs.map((ev) => (
                <tr key={ev.event_id}>
                  <td>{new Date(ev.started_at).toLocaleString()}</td>
                  <td><code>{ev.tool_id}</code></td>
                  <td><StatusBadge value={ev.policy_decision} /> <small>{ev.policy_reason}</small></td>
                  <td><StatusBadge value={ev.outcome} /></td>
                  <td>{ev.duration_ms} ms</td>
                  <td><code style={{ fontSize: 11 }}>{ev.trace_id}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {subTab === "audit" && (
        <div className="card" style={{ overflowX: "auto" }}>
          <table>
            <thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Reason</th></tr></thead>
            <tbody>
              {audits.map((a) => (
                <tr key={a.event_id}>
                  <td>{new Date(a.created_at).toLocaleString()}</td>
                  <td><code>{a.actor_id}</code> ({a.actor_role})</td>
                  <td><code>{a.action}</code></td>
                  <td><code>{a.target_type}:{a.target_id}</code></td>
                  <td>{a.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {subTab === "security" && (
        <div className="card">
          <table>
            <thead><tr><th>Artifact</th><th>Result</th><th>Findings</th><th>Digest</th><th>Scanned</th></tr></thead>
            <tbody>
              {scans.map((s) => (
                <tr key={s.id}>
                  <td><strong>{s.artifact_id}</strong></td>
                  <td><StatusBadge value={s.result} /></td>
                  <td>{s.findings_count}</td>
                  <td><code>{s.input_digest.slice(0, 12)}...</code></td>
                  <td>{new Date(s.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {subTab === "settings" && settingsData && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Emergency Kill Switches</h3>
          <div className="form-grid">
            {["global_kill_switch", "global_mcp_kill_switch", "global_download_kill_switch"].map((k) => {
              const active = Boolean(settingsData.settings[k]);
              return (
                <div key={k} className="row" style={{ justifyContent: "space-between", padding: 10, border: "1px solid var(--border)", borderRadius: 6 }}>
                  <div>
                    <strong><code>{k}</code></strong>{" "}
                    <StatusBadge value={active ? "denied" : "active"} /> ({active ? "ENGAGED" : "Normal"})
                  </div>
                  {hasAnyRole(user, ["platform_owner", "security_admin"]) && (
                    <button className={active ? "btn" : "btn btn-danger"} onClick={() => toggleSwitch(k, active)}>
                      {active ? "Disengage" : "Engage Kill Switch"}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
