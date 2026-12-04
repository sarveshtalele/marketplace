import React, { useState } from "react";
import { apiRequest, SetupStatus, UserInfo } from "../api/client";

export function AuthScreen({
  setup,
  onAuthenticated,
}: {
  setup: SetupStatus;
  onAuthenticated: (user: UserInfo) => void;
}) {
  const [username, setUsername] = useState("owner");
  const [email, setEmail] = useState("owner@local.marketplace");
  const [displayName, setDisplayName] = useState("Platform Owner");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const isBootstrap = !setup.setup_complete;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const endpoint = isBootstrap ? "/api/v1/setup/bootstrap" : "/api/v1/auth/login";
      const payload = isBootstrap
        ? { username, email, display_name: displayName, password }
        : { username, password };
      const res = await apiRequest<{ user: UserInfo }>(endpoint, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-split">
      <div className="auth-left">
        <span className="env-pill" style={{ width: "fit-content", marginBottom: 16 }}>
          {setup.env.toUpperCase()} ENVIRONMENT
        </span>
        <h1 style={{ fontSize: 28, margin: "0 0 12px" }}>Governed Agent Skills Marketplace</h1>
        <p style={{ color: "#94a3b8", maxWidth: 440 }}>
          Central control plane for Skills, Reviewed Tools, Upstream Plugin Connectors, and Streamable HTTP MCP
          Servers. Default-deny entitlements, immutable package revisions, and append-only auditability.
        </p>
      </div>
      <div className="auth-right">
        <form className="card form-grid" style={{ width: 400 }} onSubmit={handleSubmit}>
          <h2 style={{ margin: 0 }}>{isBootstrap ? "First-Run Platform Owner Setup" : "Sign In"}</h2>
          <p style={{ margin: 0, color: "var(--text-muted)", fontSize: 13 }}>
            {isBootstrap
              ? "Create the initial one-time Platform Owner account for this local marketplace."
              : "Authenticate with your local marketplace account (HttpOnly cookie session)."}
          </p>
          {error && <div className="alert-error">{error}</div>}
          <label className="form-grid">
            <span>Username</span>
            <input value={username} onChange={(e) => setUsername(e.target.value)} required minLength={3} />
          </label>
          {isBootstrap && (
            <>
              <label className="form-grid">
                <span>Email</span>
                <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
              </label>
              <label className="form-grid">
                <span>Display Name</span>
                <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
              </label>
            </>
          )}
          <label className="form-grid">
            <span>Password (min 8 chars)</span>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              minLength={8}
            />
          </label>
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? "Please wait..." : isBootstrap ? "Initialize Platform Owner" : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
}
