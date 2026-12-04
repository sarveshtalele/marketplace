import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface ToolItem {
  id: string;
  display_name: string;
  server_id: string;
  handler_ref: string;
  side_effects: string;
  risk_level: string;
  lifecycle_state: string;
  last_contract_test_status: string;
}

interface PluginItem {
  id: string;
  display_name: string;
  endpoint_url: string;
  allowed_hosts: string[];
  auth_profile_ref: string;
  secret_configured: boolean;
  health_status: string;
  lifecycle_state: string;
  snapshots: Array<{ id: string; upstream_tool_name: string; normalized_tool_id: string; approved: boolean }>;
}

export function RegistryView() {
  const [tools, setTools] = useState<ToolItem[]>([]);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [endpointUrl, setEndpointUrl] = useState("https://example.org/mcp");
  const [allowedHost, setAllowedHost] = useState("example.org");
  const [secretRef, setSecretRef] = useState("secret://local-vault/example-token");
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function load() {
    try {
      const [t, p] = await Promise.all([
        apiRequest<{ tools: ToolItem[] }>("/api/v1/admin/tools"),
        apiRequest<{ plugins: PluginItem[] }>("/api/v1/admin/plugins"),
      ]);
      setTools(t.tools);
      setPlugins(p.plugins);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load registries");
    }
  }

  useEffect(() => { load(); }, []);

  async function testTool(id: string) {
    setError(null);
    const res = await apiRequest<{ status: string }>(`/api/v1/admin/tools/${id}/test`, { method: "POST" });
    setMsg(`Contract test for ${id}: ${res.status}`);
    await load();
  }

  async function registerPlugin(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/v1/admin/plugins", {
        method: "POST",
        body: JSON.stringify({
          plugin_id: pluginId,
          display_name: pluginName,
          endpoint_url: endpointUrl,
          allowed_hosts: [allowedHost],
          auth_profile_ref: secretRef,
          resolve_dns: false,
        }),
      });
      setPluginId(""); setPluginName("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Plugin registration blocked");
    }
  }

  async function approveSnapshot(pId: string, snapId: string, approved: boolean) {
    await apiRequest(`/api/v1/admin/plugins/${pId}/tools/${snapId}/approve`, {
      method: "POST",
      body: JSON.stringify({ approved, reason: approved ? "Approved upstream tool" : "Revoked upstream tool" }),
    });
    await load();
  }

  return (
    <div>
      <div className="page-header"><h1>Tool & Plugin Registry</h1></div>
      {error && <div className="alert-error">{error}</div>}
      {msg && <div className="alert-ok">{msg}</div>}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Reviewed Tool Registry ({tools.length})</h3>
        <table>
          <thead><tr><th>Tool</th><th>Handler</th><th>Side Effects</th><th>State</th><th>Contract Test</th><th>Action</th></tr></thead>
          <tbody>
            {tools.map((t) => (
              <tr key={t.id}>
                <td><strong>{t.display_name}</strong><div><code>{t.id}</code></div></td>
                <td><code style={{ fontSize: 11 }}>{t.handler_ref}</code></td>
                <td><code>{t.side_effects}</code></td>
                <td><StatusBadge value={t.lifecycle_state} /></td>
                <td><StatusBadge value={t.last_contract_test_status} /></td>
                <td><button className="btn btn-sm" onClick={() => testTool(t.id)}>Run Contract Test</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Plugin / Connector Registry ({plugins.length})</h3>
        <form className="row" style={{ marginBottom: 12 }} onSubmit={registerPlugin}>
          <input placeholder="plugin-id" value={pluginId} onChange={(e) => setPluginId(e.target.value)} required />
          <input placeholder="Display Name" value={pluginName} onChange={(e) => setPluginName(e.target.value)} required />
          <input placeholder="https://host/mcp" value={endpointUrl} onChange={(e) => setEndpointUrl(e.target.value)} required />
          <input placeholder="allowed host" value={allowedHost} onChange={(e) => setAllowedHost(e.target.value)} required />
          <input placeholder="secret://..." value={secretRef} onChange={(e) => setSecretRef(e.target.value)} required />
          <button className="btn btn-primary" type="submit">Register Connector</button>
        </form>
        <table>
          <thead><tr><th>Connector</th><th>Endpoint</th><th>Secret Ref</th><th>Health</th><th>Upstream Tools</th></tr></thead>
          <tbody>
            {plugins.map((p) => (
              <tr key={p.id}>
                <td><strong>{p.display_name}</strong><div><code>{p.id}</code></div></td>
                <td><code>{p.endpoint_url}</code></td>
                <td><code>{p.auth_profile_ref}</code> ({p.secret_configured ? "configured" : "ref only"})</td>
                <td><StatusBadge value={p.health_status} /></td>
                <td>
                  {p.snapshots.map((s) => (
                    <div key={s.id} className="row" style={{ marginBottom: 4 }}>
                      <code>{s.normalized_tool_id}</code>
                      <StatusBadge value={s.approved ? "approved" : "pending"} />
                      <button className="btn btn-sm" onClick={() => approveSnapshot(p.id, s.id, !s.approved)}>
                        {s.approved ? "Disable" : "Approve"}
                      </button>
                    </div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
