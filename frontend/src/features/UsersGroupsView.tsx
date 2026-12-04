import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { StatusBadge } from "../components/StatusBadge";

interface UserRow {
  id: string;
  username: string;
  email: string;
  display_name: string;
  subject_type: string;
  status: string;
  roles: string[];
  group_ids: string[];
}

interface GroupRow {
  id: string;
  slug: string;
  name: string;
  description: string;
  member_ids: string[];
}

export function UsersGroupsView() {
  const [users, setUsers] = useState<UserRow[]>([]);
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const [roles, setRoles] = useState<string[]>([]);
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [roleName, setRoleName] = useState("developer");
  const [groupSlug, setGroupSlug] = useState("");
  const [groupName, setGroupName] = useState("");
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const [u, g] = await Promise.all([
        apiRequest<{ users: UserRow[]; roles_available: string[] }>("/api/v1/admin/users"),
        apiRequest<{ groups: GroupRow[] }>("/api/v1/admin/groups"),
      ]);
      setUsers(u.users);
      setRoles(u.roles_available);
      setGroups(g.groups);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load identities");
    }
  }

  useEffect(() => { load(); }, []);

  async function createUser(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/v1/admin/users", {
        method: "POST",
        body: JSON.stringify({ username, email, display_name: displayName, password, role_name: roleName }),
      });
      setUsername(""); setEmail(""); setDisplayName(""); setPassword("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create user failed");
    }
  }

  async function toggleStatus(u: UserRow) {
    const next = u.status === "active" ? "suspended" : "active";
    await apiRequest(`/api/v1/admin/users/${u.id}`, {
      method: "PATCH",
      body: JSON.stringify({ status: next, reason: `Status changed to ${next} by admin` }),
    });
    await load();
  }

  async function revokeSessions(u: UserRow) {
    await apiRequest(`/api/v1/admin/users/${u.id}/revoke-sessions`, { method: "POST" });
    await load();
  }

  async function createGroup(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await apiRequest("/api/v1/admin/groups", {
        method: "POST",
        body: JSON.stringify({ slug: groupSlug, name: groupName }),
      });
      setGroupSlug(""); setGroupName("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Create group failed");
    }
  }

  async function addMember(groupId: string) {
    const subjectId = window.prompt("Enter User ID to add to group:");
    if (!subjectId) return;
    await apiRequest(`/api/v1/admin/groups/${groupId}/members`, {
      method: "POST",
      body: JSON.stringify({ subject_id: subjectId.trim() }),
    });
    await load();
  }

  return (
    <div>
      <div className="page-header"><h1>Users & Groups</h1></div>
      {error && <div className="alert-error">{error}</div>}

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Provision User</h3>
        <form className="row" onSubmit={createUser}>
          <input placeholder="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
          <input type="email" placeholder="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          <input placeholder="Display Name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required />
          <input type="password" placeholder="Password (min 8)" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={8} />
          <select value={roleName} onChange={(e) => setRoleName(e.target.value)}>
            {roles.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
          <button className="btn btn-primary" type="submit">Create User</button>
        </form>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <h3 style={{ marginTop: 0 }}>Subjects ({users.length})</h3>
        <table>
          <thead><tr><th>Username / ID</th><th>Email</th><th>Roles</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td><strong>{u.username}</strong><div><code style={{ fontSize: 11 }}>{u.id}</code></div></td>
                <td>{u.email}</td>
                <td>{u.roles.map((r) => <code key={r} style={{ marginRight: 4 }}>{r}</code>)}</td>
                <td><StatusBadge value={u.status} /></td>
                <td className="row">
                  <button className="btn btn-sm" onClick={() => toggleStatus(u)}>
                    {u.status === "active" ? "Suspend" : "Reactivate"}
                  </button>
                  <button className="btn btn-danger btn-sm" onClick={() => revokeSessions(u)}>Revoke Sessions</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Groups</h3>
        <form className="row" style={{ marginBottom: 12 }} onSubmit={createGroup}>
          <input placeholder="group-slug" value={groupSlug} onChange={(e) => setGroupSlug(e.target.value)} required />
          <input placeholder="Group Name" value={groupName} onChange={(e) => setGroupName(e.target.value)} required />
          <button className="btn btn-primary" type="submit">Create Group</button>
        </form>
        <table>
          <thead><tr><th>Group</th><th>ID</th><th>Members</th><th>Action</th></tr></thead>
          <tbody>
            {groups.map((g) => (
              <tr key={g.id}>
                <td><strong>{g.name}</strong> (<code>{g.slug}</code>)</td>
                <td><code style={{ fontSize: 11 }}>{g.id}</code></td>
                <td>{g.member_ids.length}</td>
                <td><button className="btn btn-sm" onClick={() => addMember(g.id)}>Add Member</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
