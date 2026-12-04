import React, { useEffect, useState } from "react";
import { apiRequest, hasAnyRole, UserInfo } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface CatalogueItem {
  id: string;
  artifact_type: string;
  display_name: string;
  category: string;
  owner_team: string;
  description: string;
  risk_level: string;
  data_classification: string;
  execution_mode: string;
  global_enabled: boolean;
  current_revision: {
    id: string;
    version: string;
    revision_number: number;
    lifecycle_state: string;
    source_commit: string;
    bundle_sha256: string;
  } | null;
  access: {
    discover: boolean;
    use_or_invoke: boolean;
    use_reason: string;
    download: boolean;
    download_reason: string | null;
  };
}

interface ArtifactDetail {
  artifact: CatalogueItem;
  revisions: Array<{
    id: string;
    version: string;
    revision_number: number;
    lifecycle_state: string;
    source_commit: string;
    bundle_sha256: string;
    created_at: string;
  }>;
  effective_access: Record<string, { allowed: boolean; reason_code: string; reason_detail: string; grant_source: string | null }>;
  skill_md: string | null;
  bundle_files: Array<{ path: string; size_bytes: number }>;
  tool_contract: Record<string, unknown> | null;
  plugin_connection: Record<string, unknown> | null;
  security_scans: Array<{ id: string; result: string; findings_count: number; findings: Array<{ severity: string; rule_id: string; file_path: string; message: string }> }>;
}

export function MarketplaceView({ user }: { user: UserInfo }) {
  const [tab, setTab] = useState<"skill" | "tool" | "plugin" | "mcp_server">("skill");
  const [query, setQuery] = useState("");
  const [includeDrafts, setIncludeDrafts] = useState(true);
  const [items, setItems] = useState<CatalogueItem[]>([]);
  const [selected, setSelected] = useState<ArtifactDetail | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  // Add skill form
  const [newId, setNewId] = useState("");
  const [newName, setNewName] = useState("");
  const [newVersion, setNewVersion] = useState("1.0.0");
  const [newCategory, setNewCategory] = useState("general");
  const [newMode, setNewMode] = useState("instruction_only");
  const [newSkillMd, setNewSkillMd] = useState("---\nname: my-skill\ndescription: Custom governed skill\n---\n\n# Instructions\n");

  const isManager = hasAnyRole(user, ["platform_owner", "publisher", "security_admin", "access_admin", "approver"]);

  async function loadItems() {
    setError(null);
    try {
      const params = new URLSearchParams({ type: tab, include_drafts: String(includeDrafts && isManager) });
      if (query.trim()) params.set("q", query.trim());
      const res = await apiRequest<{ items: CatalogueItem[] }>(`/api/v1/catalogue?${params.toString()}`);
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load catalogue");
    }
  }

  useEffect(() => {
    loadItems();
  }, [tab, includeDrafts]);

  async function openDetail(type: string, id: string) {
    setError(null);
    try {
      const detail = await apiRequest<ArtifactDetail>(`/api/v1/catalogue/${type}/${id}`);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load details");
    }
  }

  async function handleAddSkill(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const res = await apiRequest<{ artifact_id: string; version: string; lifecycle_state: string }>("/api/v1/admin/skills", {
        method: "POST",
        body: JSON.stringify({
          skill_id: newId,
          display_name: newName,
          version: newVersion,
          category: newCategory,
          execution_mode: newMode,
          skill_md_content: newSkillMd,
          auto_submit: true,
        }),
      });
      setShowAddModal(false);
      setNewId("");
      setNewName("");
      setMessage(`Staged ${res.artifact_id}@${res.version} (${res.lifecycle_state})`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add skill");
    }
  }

  async function handleRemoveSkill(skillId: string) {
    const reason = window.prompt(`Enter governance reason for removing/revoking '${skillId}':`);
    if (!reason) return;
    try {
      await apiRequest(`/api/v1/admin/skills/${skillId}/remove`, {
        method: "POST",
        body: JSON.stringify({ reason, purge_draft: false }),
      });
      setSelected(null);
      setMessage(`Skill '${skillId}' removed/revoked.`);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Remove failed");
    }
  }

  async function handleRollback(artifactId: string, revisionId: string) {
    const reason = window.prompt("Enter rollback reason:");
    if (!reason) return;
    try {
      await apiRequest(`/api/v1/admin/releases/${artifactId}/rollback`, {
        method: "POST",
        body: JSON.stringify({ target_revision_id: revisionId, reason }),
      });
      setMessage(`Rolled back ${artifactId}`);
      await openDetail("skill", artifactId);
      await loadItems();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rollback failed");
    }
  }

  async function handleRequestDownloadTicket(skillId: string) {
    setError(null);
    try {
      const res = await apiRequest<{ ticket: string; version: string; bundle_sha256: string }>("/api/v1/downloads/tickets", {
        method: "POST",
        body: JSON.stringify({ skill_id: skillId }),
      });
      setMessage(`One-time ticket issued for ${skillId}@${res.version}: agent-skills install --ticket ${res.ticket} --dest ~/.claude/skills`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to issue ticket");
    }
  }

  async function handleRequestAccess(type: string, id: string) {
    const reason = window.prompt(`Business reason to request access for ${id}:`);
    if (!reason) return;
    try {
      await apiRequest("/api/v1/access-requests", {
        method: "POST",
        body: JSON.stringify({
          resource_type: type,
          resource_id: id,
          action: type === "skill" ? "read" : type === "tool" ? "invoke" : "connect",
          reason,
        }),
      });
      setMessage(`Access request submitted for ${id}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    }
  }

  return (
    <div>
      <div className="page-header">
        <h1>Marketplace</h1>
        <div className="row">
          <input
            placeholder="Search catalogue..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && loadItems()}
          />
          <button className="btn" onClick={loadItems}>Search</button>
          {isManager && (
            <label className="row" style={{ fontSize: 12 }}>
              <input type="checkbox" checked={includeDrafts} onChange={(e) => setIncludeDrafts(e.target.checked)} />
              Include drafts/pending
            </label>
          )}
          {hasAnyRole(user, ["platform_owner", "publisher"]) && (
            <button className="btn btn-primary" onClick={() => setShowAddModal(true)}>+ Add Skill</button>
          )}
        </div>
      </div>

      {error && <div className="alert-error">{error}</div>}
      {message && <div className="alert-ok">{message}</div>}

      <div className="tabs">
        {(["skill", "tool", "plugin", "mcp_server"] as const).map((t) => (
          <button key={t} className={`tab-btn ${tab === t ? "active" : ""}`} onClick={() => setTab(t)}>
            {t === "skill" ? "Skills" : t === "tool" ? "Tools" : t === "plugin" ? "Plugins" : "MCP Servers"}
          </button>
        ))}
      </div>

      <div className="card" style={{ overflowX: "auto" }}>
        <table>
          <thead>
            <tr>
              <th>Artifact</th>
              <th>Version / State</th>
              <th>Execution Mode</th>
              <th>Risk</th>
              <th>Your Access</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr><td colSpan={6} style={{ color: "var(--text-muted)" }}>No matching artifacts visible for your identity.</td></tr>
            ) : (
              items.map((item) => (
                <tr key={item.id}>
                  <td>
                    <strong>{item.display_name}</strong>
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      <code>{item.id}</code> · {item.category}
                    </div>
                  </td>
                  <td>
                    {item.current_revision ? (
                      <>
                        <code>v{item.current_revision.version}</code>{" "}
                        <StatusBadge value={item.current_revision.lifecycle_state} />
                      </>
                    ) : (
                      <StatusBadge value="unpublished" />
                    )}
                  </td>
                  <td><code>{item.execution_mode}</code></td>
                  <td><StatusBadge value={item.risk_level} /></td>
                  <td>
                    <StatusBadge value={item.access.use_or_invoke ? "allowed" : "denied"} />
                    {item.artifact_type === "skill" && (
                      <span style={{ marginLeft: 6 }}>
                        DL: <StatusBadge value={item.access.download ? "allowed" : "denied"} />
                      </span>
                    )}
                  </td>
                  <td className="row">
                    <button className="btn btn-sm" onClick={() => openDetail(item.artifact_type, item.id)}>Details</button>
                    {!item.access.use_or_invoke && (
                      <button className="btn btn-sm" onClick={() => handleRequestAccess(item.artifact_type, item.id)}>
                        Request Access
                      </button>
                    )}
                    {item.artifact_type === "skill" && item.access.download && (
                      <button className="btn btn-sm btn-primary" onClick={() => handleRequestDownloadTicket(item.id)}>
                        Get Install Ticket
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {selected && (
        <div className="modal-backdrop" onClick={() => setSelected(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="page-header">
              <div>
                <h2 style={{ margin: 0 }}>{selected.artifact.display_name}</h2>
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  <code>{selected.artifact.id}</code> · {selected.artifact.artifact_type} · {selected.artifact.execution_mode}
                </div>
              </div>
              <div className="row">
                {selected.artifact.artifact_type === "skill" && hasAnyRole(user, ["platform_owner", "security_admin"]) && (
                  <button className="btn btn-danger btn-sm" onClick={() => handleRemoveSkill(selected.artifact.id)}>
                    Remove Skill
                  </button>
                )}
                <button className="btn btn-sm" onClick={() => setSelected(null)}>Close</button>
              </div>
            </div>

            <p>{selected.artifact.description}</p>

            <h4>Effective Policy</h4>
            <div className="row" style={{ marginBottom: 12 }}>
              {Object.entries(selected.effective_access).map(([act, info]) => (
                <span key={act} title={info.reason_detail} className="card" style={{ padding: "6px 10px" }}>
                  <strong>{act}:</strong> <StatusBadge value={info.allowed ? "allowed" : "denied"} />{" "}
                  <small>({info.reason_code})</small>
                </span>
              ))}
            </div>

            <h4>Versions & Immutable Revisions ({selected.revisions.length})</h4>
            <table>
              <thead>
                <tr><th>Version</th><th>State</th><th>SHA-256</th><th>Action</th></tr>
              </thead>
              <tbody>
                {selected.revisions.map((r) => (
                  <tr key={r.id}>
                    <td><code>{r.version} (rev {r.revision_number})</code></td>
                    <td><StatusBadge value={r.lifecycle_state} /></td>
                    <td><code>{r.bundle_sha256 ? r.bundle_sha256.slice(0, 12) + "..." : "n/a"}</code></td>
                    <td>
                      {r.id !== selected.artifact.current_revision?.id &&
                        r.lifecycle_state === "deprecated" &&
                        hasAnyRole(user, ["platform_owner"]) && (
                          <button className="btn btn-sm" onClick={() => handleRollback(selected.artifact.id, r.id)}>
                            Rollback Here
                          </button>
                        )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>

            {selected.security_scans.length > 0 && (
              <>
                <h4>Latest Security Scan</h4>
                {selected.security_scans.slice(0, 1).map((s) => (
                  <div key={s.id} className="card" style={{ marginBottom: 12 }}>
                    Result: <StatusBadge value={s.result} /> · Findings: {s.findings_count}
                    {s.findings.map((f, idx) => (
                      <div key={idx} style={{ fontSize: 12, marginTop: 4 }}>
                        <StatusBadge value={f.severity} /> <code>{f.rule_id}</code> ({f.file_path}): {f.message}
                      </div>
                    ))}
                  </div>
                ))}
              </>
            )}

            {selected.skill_md && (
              <>
                <h4>SKILL.md</h4>
                <pre className="code-block" style={{ maxHeight: 240 }}>{selected.skill_md}</pre>
              </>
            )}

            {selected.bundle_files.length > 0 && (
              <>
                <h4>Package Files ({selected.bundle_files.length})</h4>
                <div style={{ maxHeight: 140, overflowY: "auto", fontSize: 12 }}>
                  {selected.bundle_files.map((f) => (
                    <div key={f.path}><code>{f.path}</code> ({f.size_bytes} B)</div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {showAddModal && (
        <div className="modal-backdrop" onClick={() => setShowAddModal(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2 style={{ marginTop: 0 }}>Add Governed Skill</h2>
            <form className="form-grid" onSubmit={handleAddSkill}>
              <label className="form-grid">
                <span>Skill ID (slug)</span>
                <input value={newId} onChange={(e) => setNewId(e.target.value)} placeholder="my-custom-skill" required />
              </label>
              <label className="form-grid">
                <span>Display Name</span>
                <input value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="My Custom Skill" required />
              </label>
              <div className="row">
                <label className="form-grid" style={{ flex: 1 }}>
                  <span>Version</span>
                  <input value={newVersion} onChange={(e) => setNewVersion(e.target.value)} required />
                </label>
                <label className="form-grid" style={{ flex: 1 }}>
                  <span>Category</span>
                  <input value={newCategory} onChange={(e) => setNewCategory(e.target.value)} required />
                </label>
                <label className="form-grid" style={{ flex: 1 }}>
                  <span>Execution Mode</span>
                  <select value={newMode} onChange={(e) => setNewMode(e.target.value)}>
                    <option value="instruction_only">instruction_only</option>
                    <option value="instruction_and_local_assets">instruction_and_local_assets</option>
                  </select>
                </label>
              </div>
              <label className="form-grid">
                <span>SKILL.md Contents</span>
                <textarea rows={8} value={newSkillMd} onChange={(e) => setNewSkillMd(e.target.value)} required />
              </label>
              <div className="row" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setShowAddModal(false)}>Cancel</button>
                <button type="submit" className="btn btn-primary">Scan & Stage Revision</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
