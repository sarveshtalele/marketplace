import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface EntitlementItem {
  id: string;
  subject_type: string;
  subject_id: string;
  resource_type: string;
  resource_id: string;
  action: string;
  effect: string;
  environment: string;
  reason: string;
}

interface AccessReqItem {
  id: string;
  requester_id: string;
  resource_type: string;
  resource_id: string;
  action: string;
  reason: string;
  status: string;
}

export function AccessMatrixView() {
  const [entitlements, setEntitlements] = useState<EntitlementItem[]>([]);
  const [requests, setRequests] = useState<AccessReqItem[]>([]);
  const [subjectType, setSubjectType] = useState("user");
  const [subjectId, setSubjectId] = useState("");
  const [resourceType, setResourceType] = useState("skill");
  const [resourceId, setResourceId] = useState("*");
  const [action, setAction] = useState("read");
  const [effect, setEffect] = useState("allow");
  const [reason, setReason] = useState("");

  // Policy simulator
  const [simSubject, setSimSubject] = useState("");
  const [simType, setSimType] = useState("skill");
  const [simResource, setSimResource] = useState("junit-generator");
  const [simAction, setSimAction] = useState("read");
  const [simResult, setSimResult] = useState<{ allowed: boolean; reason_code: string; reason_detail: string; trace: Array<{ step: string; outcome: string; detail: string }> } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const [e, r] = await Promise.all([
        apiRequest<{ entitlements: EntitlementItem[] }>("/api/v1/admin/entitlements"),
        apiRequest<{ requests: AccessReqItem[] }>("/api/v1/access-requests?all=true"),
      ]);
      setEntitlements(e.entitlements);
      setRequests(r.requests);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load policy state");
    }
  }

  useEffect(() => { load(); }, []);

  async function grant(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/v1/admin/entitlements", {
        method: "POST",
        body: JSON.stringify({
          subject_type: subjectType,
          subject_id: subjectId,
          resource_type: resourceType,
          resource_id: resourceId,
          action,
          effect,
          reason,
        }),
      });
      setReason("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Grant failed");
    }
  }

  async function revokeGrant(id: string) {
    const r = window.prompt("Reason for revoking entitlement:");
    if (!r) return;
    await apiRequest(`/api/v1/admin/entitlements/${id}/revoke`, {
      method: "POST",
      body: JSON.stringify({ reason: r }),
    });
    await load();
  }

  async function decideReq(id: string, decision: "approved" | "denied") {
    const r = window.prompt(`Reason for ${decision}:`) || `${decision} by admin`;
    await apiRequest(`/api/v1/admin/access-requests/${id}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, reason: r }),
    });
    await load();
  }

  async function runSimulator(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      const res = await apiRequest<typeof simResult>("/api/v1/admin/policies/simulate", {
        method: "POST",
        body: JSON.stringify({
          subject_id: simSubject,
          resource_type: simType,
          resource_id: simResource,
          action: simAction,
        }),
      });
      setSimResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    }
  }

  return (
    <div>
      <div className="page-header"><h1>Access Policies & Simulator</h1></div>
      {error && <div className="alert-error">{error}</div>}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Grant or Deny Entitlement</h3>
        <form className="row" onSubmit={grant}>
          <select value={subjectType} onChange={(e) => setSubjectType(e.target.value)}>
            <option value="user">user</option>
            <option value="group">group</option>
            <option value="role">role</option>
          </select>
          <input placeholder="Subject ID or role" value={subjectId} onChange={(e) => setSubjectId(e.target.value)} required />
          <select value={resourceType} onChange={(e) => setResourceType(e.target.value)}>
            <option value="skill">skill</option>
            <option value="tool">tool</option>
            <option value="plugin">plugin</option>
            <option value="mcp_server">mcp_server</option>
          </select>
          <input placeholder="Resource ID or *" value={resourceId} onChange={(e) => setResourceId(e.target.value)} required />
          <input placeholder="Action (*, discover, read, download, invoke)" value={action} onChange={(e) => setAction(e.target.value)} required />
          <select value={effect} onChange={(e) => setEffect(e.target.value)}>
            <option value="allow">allow</option>
            <option value="deny">deny</option>
          </select>
          <input placeholder="Mandatory reason" value={reason} onChange={(e) => setReason(e.target.value)} required minLength={3} />
          <button className="btn btn-primary" type="submit">Commit Policy</button>
        </form>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Policy Simulator (Non-Executing PDP Trace)</h3>
        <form className="row" onSubmit={runSimulator}>
          <input placeholder="User ID" value={simSubject} onChange={(e) => setSimSubject(e.target.value)} required />
          <select value={simType} onChange={(e) => setSimType(e.target.value)}>
            <option value="skill">skill</option>
            <option value="tool">tool</option>
            <option value="plugin">plugin</option>
            <option value="mcp_server">mcp_server</option>
          </select>
          <input placeholder="Resource ID" value={simResource} onChange={(e) => setSimResource(e.target.value)} required />
          <input placeholder="Action" value={simAction} onChange={(e) => setSimAction(e.target.value)} required />
          <button className="btn" type="submit">Simulate</button>
        </form>
        {simResult && (
          <div style={{ marginTop: 12 }}>
            Decision: <StatusBadge value={simResult.allowed ? "allowed" : "denied"} />{" "}
            <code>{simResult.reason_code}</code> — {simResult.reason_detail}
            <ul style={{ fontSize: 12 }}>
              {simResult.trace.map((t, i) => (
                <li key={i}><code>{t.step}</code> [{t.outcome}]: {t.detail}</li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {requests.some((r) => r.status === "pending") && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h3 style={{ marginTop: 0 }}>Pending Access Requests</h3>
          <table>
            <thead><tr><th>Requester</th><th>Resource</th><th>Action</th><th>Reason</th><th>Decision</th></tr></thead>
            <tbody>
              {requests.filter((r) => r.status === "pending").map((r) => (
                <tr key={r.id}>
                  <td><code>{r.requester_id}</code></td>
                  <td><code>{r.resource_type}:{r.resource_id}</code></td>
                  <td><code>{r.action}</code></td>
                  <td>{r.reason}</td>
                  <td className="row">
                    <button className="btn btn-primary btn-sm" onClick={() => decideReq(r.id, "approved")}>Approve</button>
                    <button className="btn btn-danger btn-sm" onClick={() => decideReq(r.id, "denied")}>Deny</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Active Entitlements ({entitlements.length})</h3>
        <table>
          <thead><tr><th>Subject</th><th>Resource</th><th>Action</th><th>Effect</th><th>Reason</th><th>Action</th></tr></thead>
          <tbody>
            {entitlements.map((e) => (
              <tr key={e.id}>
                <td><code>{e.subject_type}:{e.subject_id}</code></td>
                <td><code>{e.resource_type}:{e.resource_id}</code></td>
                <td><code>{e.action}</code></td>
                <td><StatusBadge value={e.effect} /></td>
                <td>{e.reason}</td>
                <td><button className="btn btn-danger btn-sm" onClick={() => revokeGrant(e.id)}>Revoke</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
