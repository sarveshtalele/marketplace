import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface ReleaseItem {
  id: string;
  artifact_id: string;
  artifact_type: string;
  display_name: string;
  risk_level: string;
  version: string;
  revision_number: number;
  lifecycle_state: string;
  source_commit: string;
  bundle_sha256: string;
  scan_result: string;
  findings_count: number;
}

export function ReleasesSourcesView() {
  const [releases, setReleases] = useState<ReleaseItem[]>([]);
  const [sourceInfo, setSourceInfo] = useState<{ repo: string; pinned_commit: string; local_clone_exists: boolean } | null>(null);
  const [commitSha, setCommitSha] = useState("396a68da16d3b4a3629b731c119675e1def3defa");
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  async function load() {
    try {
      const [rel, src] = await Promise.all([
        apiRequest<{ releases: ReleaseItem[] }>("/api/v1/admin/releases"),
        apiRequest<{ default_source: typeof sourceInfo }>("/api/v1/admin/sources"),
      ]);
      setReleases(rel.releases);
      setSourceInfo(src.default_source);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load releases");
    }
  }

  useEffect(() => { load(); }, []);

  async function syncNow() {
    setError(null); setMsg(null);
    try {
      const res = await apiRequest<{ commit_sha: string; summary: { staged: number; skipped: number; failed: number } }>("/api/v1/admin/catalogue/sync", {
        method: "POST",
        body: JSON.stringify({ commit_sha: commitSha, fetch_remote: false, auto_submit: true }),
      });
      setMsg(`Synced commit ${res.commit_sha.slice(0, 12)}: staged=${res.summary.staged}, skipped=${res.summary.skipped}, failed=${res.summary.failed}`);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed");
    }
  }

  async function releaseAction(revId: string, action: "submit" | "approve" | "reject" | "revoke") {
    setError(null);
    try {
      if (action === "submit") {
        await apiRequest(`/api/v1/admin/releases/${revId}/submit`, { method: "POST" });
      } else {
        const reason = window.prompt(`Reason to ${action}:`) || `${action} via Release Center`;
        await apiRequest(`/api/v1/admin/releases/${revId}/${action}`, {
          method: "POST",
          body: JSON.stringify({ reason, publish_immediately: true }),
        });
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    }
  }

  return (
    <div>
      <div className="page-header"><h1>Source Sync & Release Center</h1></div>
      {error && <div className="alert-error">{error}</div>}
      {msg && <div className="alert-ok">{msg}</div>}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Source Repository ({sourceInfo?.repo || "sarveshtalele/agent-skills"})</h3>
        <div className="row">
          <input style={{ minWidth: 340 }} value={commitSha} onChange={(e) => setCommitSha(e.target.value)} />
          <button className="btn btn-primary" onClick={syncNow}>Sync Pinned Commit</button>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Local clone: {sourceInfo?.local_clone_exists ? "Present" : "Will clone on sync"}
          </span>
        </div>
      </div>

      <div className="card" style={{ overflowX: "auto" }}>
        <h3 style={{ marginTop: 0 }}>Artifact Revisions & Approval Queue ({releases.length})</h3>
        <table>
          <thead><tr><th>Artifact</th><th>Version</th><th>State</th><th>Scan</th><th>Digest</th><th>Actions</th></tr></thead>
          <tbody>
            {releases.map((r) => (
              <tr key={r.id}>
                <td><strong>{r.display_name}</strong> <code>({r.artifact_type})</code></td>
                <td><code>{r.version} rev{r.revision_number}</code></td>
                <td><StatusBadge value={r.lifecycle_state} /></td>
                <td><StatusBadge value={r.scan_result} /> ({r.findings_count})</td>
                <td><code>{r.bundle_sha256 ? r.bundle_sha256.slice(0, 10) + "..." : "n/a"}</code></td>
                <td className="row">
                  {["draft", "quarantined"].includes(r.lifecycle_state) && (
                    <button className="btn btn-sm" onClick={() => releaseAction(r.id, "submit")}>Submit</button>
                  )}
                  {r.lifecycle_state === "pending_approval" && (
                    <>
                      <button className="btn btn-primary btn-sm" onClick={() => releaseAction(r.id, "approve")}>Approve & Publish</button>
                      <button className="btn btn-danger btn-sm" onClick={() => releaseAction(r.id, "reject")}>Reject</button>
                    </>
                  )}
                  {r.lifecycle_state === "published" && (
                    <button className="btn btn-danger btn-sm" onClick={() => releaseAction(r.id, "revoke")}>Revoke</button>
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
