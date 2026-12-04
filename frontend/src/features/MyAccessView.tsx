import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface EntitlementRow {
  id: string;
  subject_type: string;
  resource_type: string;
  resource_id: string;
  action: string;
  effect: string;
  environment: string;
  valid_until: string | null;
  reason: string;
}

interface AccessReqRow {
  id: string;
  resource_type: string;
  resource_id: string;
  action: string;
  environment: string;
  reason: string;
  status: string;
  review_reason: string | null;
  created_at: string;
}

export function MyAccessView() {
  const [entitlements, setEntitlements] = useState<EntitlementRow[]>([]);
  const [requests, setRequests] = useState<AccessReqRow[]>([]);
  const [resType, setResType] = useState("skill");
  const [resId, setResId] = useState("");
  const [action, setAction] = useState("read");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const [e, r] = await Promise.all([
        apiRequest<{ entitlements: EntitlementRow[] }>("/api/v1/me/entitlements"),
        apiRequest<{ requests: AccessReqRow[] }>("/api/v1/access-requests"),
      ]);
      setEntitlements(e.entitlements);
      setRequests(r.requests);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load access");
    }
  }

  useEffect(() => { load(); }, []);

  async function submitRequest(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/v1/access-requests", {
        method: "POST",
        body: JSON.stringify({ resource_type: resType, resource_id: resId, action, reason }),
      });
      setResId("");
      setReason("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit request");
    }
  }

  async function cancelRequest(id: string) {
    await apiRequest(`/api/v1/access-requests/${id}/cancel`, { method: "POST" });
    await load();
  }

  return (
    <div>
      <div className="page-header"><h1>My Access & Access Requests</h1></div>
      {error && <div className="alert-error">{error}</div>}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Request Access</h3>
        <form className="row" onSubmit={submitRequest}>
          <select value={resType} onChange={(e) => setResType(e.target.value)}>
            <option value="skill">skill</option>
            <option value="tool">tool</option>
            <option value="plugin">plugin</option>
            <option value="mcp_server">mcp_server</option>
          </select>
          <input placeholder="Artifact ID (e.g. junit-generator)" value={resId} onChange={(e) => setResId(e.target.value)} required />
          <input placeholder="Action (read/download/invoke)" value={action} onChange={(e) => setAction(e.target.value)} required />
          <input placeholder="Business justification" style={{ flex: 1, minWidth: 220 }} value={reason} onChange={(e) => setReason(e.target.value)} required minLength={5} />
          <button className="btn btn-primary" type="submit">Submit Request</button>
        </form>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Active Entitlements</h3>
        <table>
          <thead><tr><th>Resource</th><th>Action</th><th>Effect</th><th>Source</th><th>Expires</th><th>Reason</th></tr></thead>
          <tbody>
            {entitlements.length === 0 ? (
              <tr><td colSpan={6} style={{ color: "var(--text-muted)" }}>No entitlements granted yet (default deny).</td></tr>
            ) : entitlements.map((e) => (
              <tr key={e.id}>
                <td><code>{e.resource_type}:{e.resource_id}</code></td>
                <td><code>{e.action}</code></td>
                <td><StatusBadge value={e.effect} /></td>
                <td>{e.subject_type}</td>
                <td>{e.valid_until ? new Date(e.valid_until).toLocaleString() : "No expiry"}</td>
                <td>{e.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>My Access Requests</h3>
        <table>
          <thead><tr><th>Resource</th><th>Action</th><th>Status</th><th>Reason</th><th>Action</th></tr></thead>
          <tbody>
            {requests.map((r) => (
              <tr key={r.id}>
                <td><code>{r.resource_type}:{r.resource_id}</code></td>
                <td><code>{r.action}</code></td>
                <td><StatusBadge value={r.status} /></td>
                <td>{r.reason} {r.review_reason ? `(${r.review_reason})` : ""}</td>
                <td>
                  {r.status === "pending" && (
                    <button className="btn btn-sm" onClick={() => cancelRequest(r.id)}>Cancel</button>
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
