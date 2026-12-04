import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface TokenItem {
  id: string;
  jti: string;
  name: string;
  scopes: string[];
  expires_at: string;
  revoked_at: string | null;
  last_used_at: string | null;
}

export function ConnectMcpView() {
  const [info, setInfo] = useState<{ endpoint_url: string; transport: string; protocol_target: string; client_configs: Record<string, unknown>; local_installer_command: string } | null>(null);
  const [tokens, setTokens] = useState<TokenItem[]>([]);
  const [scopes, setScopes] = useState<string[]>([]);
  const [tokenName, setTokenName] = useState("claude-code-local");
  const [selectedScopes, setSelectedScopes] = useState<string[]>(["marketplace.read", "skill.read", "skill.download", "tool.invoke"]);
  const [issuedSecret, setIssuedSecret] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const [ci, tk] = await Promise.all([
        apiRequest<typeof info>("/api/v1/mcp/connection-info"),
        apiRequest<{ available_scopes: string[]; tokens: TokenItem[] }>("/api/v1/tokens"),
      ]);
      setInfo(ci);
      setTokens(tk.tokens);
      setScopes(tk.available_scopes);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load connection info");
    }
  }

  useEffect(() => { load(); }, []);

  async function createToken(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setIssuedSecret(null);
    try {
      const res = await apiRequest<{ token: string }>("/api/v1/tokens", {
        method: "POST",
        body: JSON.stringify({ name: tokenName, scopes: selectedScopes, ttl_days: 30 }),
      });
      setIssuedSecret(res.token);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Token creation failed");
    }
  }

  async function revokeToken(id: string) {
    await apiRequest(`/api/v1/tokens/${id}/revoke`, { method: "POST" });
    await load();
  }

  function toggleScope(s: string) {
    setSelectedScopes((prev) => (prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s]));
  }

  return (
    <div>
      <div className="page-header"><h1>Connect MCP & Local Installer</h1></div>
      {error && <div className="alert-error">{error}</div>}

      {issuedSecret && (
        <div className="alert-ok">
          <strong>Save this personal token now — it will never be displayed again:</strong>
          <div><code>{issuedSecret}</code></div>
        </div>
      )}

      {info && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h3 style={{ marginTop: 0 }}>Remote MCP Endpoint ({info.transport} · spec {info.protocol_target})</h3>
          <p><code>{info.endpoint_url}</code></p>
          <h4>Client Configuration (Claude Code / VS Code / Claude Desktop)</h4>
          <pre className="code-block">{JSON.stringify(info.client_configs, null, 2)}</pre>
          <h4>Local Skill CLI Installer</h4>
          <pre className="code-block">{info.local_installer_command}</pre>
        </div>
      )}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Issue Personal API / MCP Bearer Token</h3>
        <form className="form-grid" onSubmit={createToken}>
          <div className="row">
            <input value={tokenName} onChange={(e) => setTokenName(e.target.value)} placeholder="Token label" required />
            <button className="btn btn-primary" type="submit">Generate Token</button>
          </div>
          <div className="row">
            {scopes.map((s) => (
              <label key={s} className="row" style={{ fontSize: 12 }}>
                <input type="checkbox" checked={selectedScopes.includes(s)} onChange={() => toggleScope(s)} />
                <code>{s}</code>
              </label>
            ))}
          </div>
        </form>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>My Tokens</h3>
        <table>
          <thead><tr><th>Name</th><th>Scopes</th><th>Status</th><th>Expires</th><th>Action</th></tr></thead>
          <tbody>
            {tokens.map((t) => (
              <tr key={t.id}>
                <td><strong>{t.name}</strong></td>
                <td>{t.scopes.map((s) => <code key={s} style={{ marginRight: 4 }}>{s}</code>)}</td>
                <td><StatusBadge value={t.revoked_at ? "revoked" : "active"} /></td>
                <td>{new Date(t.expires_at).toLocaleDateString()}</td>
                <td>
                  {!t.revoked_at && (
                    <button className="btn btn-danger btn-sm" onClick={() => revokeToken(t.id)}>Revoke</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
