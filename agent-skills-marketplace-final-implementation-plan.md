# Governed Agent Skills Marketplace — Final Implementation Plan

**Status:** Architecture and delivery blueprint  
**Date:** 4 December 2026  
**Repository target:** `sarveshtalele/agent-skills-marketplace` (private)  
**Existing skills source:** `sarveshtalele/agent-skills` (private; source of truth)  
**Delivery order:** GitHub repository → local development and acceptance tests → Azure App Service migration using Kudu ZIP Deploy

---

## 1. Executive decision

Build a private, governed marketplace that manages three distinct catalogue object types:

1. **Skills** — instruction-led packages distributed to developers and exposed to AI clients through governed MCP resources. A skill is not assumed to be an executable MCP tool.
2. **Tools** — callable operations with a versioned JSON input schema, a reviewed handler, an explicit risk classification and per-tool invocation permissions.
3. **Plugins / Connectors** — in this plan, “plugin” means an approved integration to an upstream MCP server or external API (not the retired ChatGPT Plugins framework). Each connector has an endpoint, authentication profile, allowed tool set, secret references and egress policy. Its tools remain individually governable.

The marketplace also manages **MCP server registrations** (the server/runtime that publishes tools) as a fourth governance object. This prevents conflating a skill package, an MCP tool and an upstream MCP server.

### Recommended initial architecture

- **Frontend:** React + TypeScript + Vite; served by the FastAPI application in the initial release to keep the portal and API same-origin.
- **Control plane:** Python FastAPI for identity, catalogue, entitlements, approvals, package downloads, admin APIs and audit queries.
- **Remote MCP:** separate Python process/service using Streamable HTTP at `/mcp`.
- **Local installer:** Python CLI run on the developer's machine; redeems a short-lived ticket and installs only into a user-selected local skills directory.
- **Database:** SQLite for quick local development; PostgreSQL for multi-user local acceptance and Azure. Use Alembic migrations before expanding the schema.
- **Skill source:** the existing private `sarveshtalele/agent-skills` repo, pinned to a reviewed full commit SHA. Synchronize, validate, scan, approve and then publish an immutable package snapshot.
- **Artifact storage:** local immutable bundle directory during development. In Azure, use a versioned bundle included in each deployment artifact for the first cut, or preferably a private Blob container with managed-identity access once package size/release frequency makes duplicated app ZIPs inconvenient.
- **GitHub:** private source-control and CI/release artifact host. GitHub is not the always-on remote MCP runtime.
- **Azure later:** two Linux Web Apps (control plane + remote MCP) under an App Service Plan, sharing PostgreSQL and the same immutable skill bundle. Deploy code through Kudu ZIP Deploy API / `az webapp deploy`; do not use the Kudu Zip Push Deploy browser UI for Linux.

### Non-negotiable design rules

- Default deny. No user gets access merely because an artefact appears in the catalogue.
- Discovery, read/use, invoke, download/install, configure and administer are separate actions.
- A `tools/list` result is not an authorization boundary. Every `tools/call`, resource read and download redemption must re-evaluate permissions.
- The server must not pretend it can write to a developer's local filesystem. Installation is performed by a local installer.
- A `SKILL.md` is instructions and package metadata, not proof of a callable implementation.
- A plugin endpoint is never accepted as an arbitrary user-controlled URL. Admin-approved hosts and egress rules prevent SSRF.
- Never store GitHub PATs, upstream API keys, OAuth refresh tokens or MCP bearer tokens in Git, logs or the skill package.
- Immutable published revisions. Never mutate the content behind a published version ID.

---

## 2. Scope and release boundaries

### V1 — required for the governed marketplace

- Private GitHub repo and CI.
- Admin and developer accounts (local identity for local development; Entra integration before Azure production exposure).
- Skill catalogue sync and immutable package versioning.
- Marketplace browse/search/detail screens.
- Separate per-user and per-group access to each skill, tool, plugin and MCP server.
- Global policy switches and per-artifact publication state.
- Remote MCP service with authenticated marketplace tools and individually governed executable tools.
- Local package installer and secure one-time download tickets.
- User and group administration.
- Tool/plugin/server registry and approval lifecycle.
- Execution logs, admin audit logs, security scan records and access-decision explanations.
- Local SQLite and PostgreSQL test modes.
- Reproducible local setup, smoke tests and end-to-end acceptance suite.
- Deployment ZIP packaging scripts designed for later Azure App Service Kudu ZIP Deploy.

### V1 explicitly does not do

- Auto-execute every skill just because a `SKILL.md` exists.
- Run arbitrary user-supplied shell or Python code inside the web/API process.
- Auto-launch any nested `mcp.json` from a skill package without separate approval and isolation.
- Accept arbitrary third-party MCP endpoints from developers.
- Claim that revoking marketplace access deletes a previously downloaded local copy. It blocks future remote use/download; remote deletion of a local copy requires a separate device-management agent and device enrollment.
- Treat GitHub Actions as a persistent MCP host.
- Add billing, public multi-tenant SaaS plans or a public plugin marketplace in the initial release.

### Later release options

- Enterprise multi-tenant tenancy and organizational policy inheritance.
- Entra ID / OAuth-based SSO, SCIM provisioning, conditional access and managed device posture.
- Isolated tool execution workers for higher-risk scripts and browser automation.
- Blob-backed content-addressed package storage, malware scanning pipeline and signed manifests.
- Approval routing, change tickets, temporary elevation and break-glass access.
- Usage quotas, cost attribution and chargeback.

---

## 3. Existing project review: findings and corrections

The current `agent-skills-platform.zip` is a useful working prototype. It contains a React portal, FastAPI control plane, SQLite/PostgreSQL-compatible data layer, Streamable HTTP MCP service, local installer, source synchronizer, archive-integrity checks and starter tests. Its current visible UI has Overview, Marketplace, Users & Access, Execution Audit, Connect MCP and Settings.

It is not yet the complete marketplace described in this plan. The following changes are required before calling it production-ready.

| Existing gap / risk | Why it matters | Required correction |
|---|---|---|
| Current remote MCP exposes six marketplace-management tools; it does not yet publish the entire approved tool registry | Users cannot get governed access to each real tool | Add a versioned tool registry and filtered dynamic `tools/list`; add one reviewed handler per callable tool |
| The current entitlement model is user × skill with discover/use/download flags | It cannot govern individual tools, plugins, upstream servers, environments, groups or approvals | Replace with resource-based entitlements over typed artefacts and action scopes |
| Existing user roles are effectively admin/developer | Too much authority is concentrated in one admin role | Add Platform Owner, Security Admin, Publisher/Approver, Access Admin, Developer, Auditor and Service Account roles |
| Existing bearer token model is application-managed | It is suitable for local testing but is not a full enterprise OAuth authorization server | Keep personal opaque tokens for local/dev; implement Entra-backed OAuth/OIDC and MCP protected-resource metadata for hosted remote MCP |
| Web session is stored client-side | Browser storage increases token theft impact | Use secure, HttpOnly, SameSite cookies for browser sessions with CSRF protection; never put web session credentials in localStorage |
| Database schema is initialized with hand-written `CREATE TABLE IF NOT EXISTS` / `ALTER TABLE` | Schema changes become hard to review, roll back and safely deploy | Introduce Alembic migrations; require a migration check in CI and a controlled migration step before app restart |
| `audit_events` is a basic action/outcome/detail log | Insufficient for incident response and tool invocation traceability | Split append-only admin audit from MCP execution events; include trace, subject, artefact revision, tool, decision, duration and redacted metadata |
| Existing UI has no separate Tool Registry, Plugin Registry, Approval Queue, Security Center or per-tool access matrix | Admin cannot govern every object type | Add the screen map in Section 8 |
| Admin logic can bypass some individual entitlement restrictions | Admin access may inadvertently become a blanket execution capability | Separate metadata administration from execution. Use explicit break-glass grants for privileged invocation; global kill switches always apply |
| The current package sync validates the source catalogue but has no complete review/approval workflow | A new source commit could otherwise become available without an auditable publication decision | Sync into `quarantined`; inspect diff and scans; approve a specific immutable revision; publish only that revision |
| Current project does not implement an upstream connector lifecycle | A plugin URL/credential can become an SSRF or secret-leak vector | Add connector review, host allowlists, egress validation, secret references and tool-level grants |
| Only some activities are logged; there is no complete event around every MCP tool call | Calls, policy denials and failures can go missing | Add middleware/handler instrumentation with `start → decision → result/error` events and correlation IDs |
| SQLite is unsuitable on ephemeral multi-instance web storage | Restarts or scale-out can split/lose users and permissions | SQLite local-only; PostgreSQL shared for hosted use; no SQLite file on App Service local storage |
| The API and MCP processes currently expect a local skill directory | Separate App Service web apps do not share their local wwwroot directories | Deploy an identical immutable bundle with each ZIP for V1, or read the same private Blob bundle by immutable revision |
| Current archive code has safe-path checks but no signed release provenance | Hash validation protects integrity against the catalogue hash, not publisher identity or release approval by itself | Store source commit, manifest digest, scan result and approver; sign the release manifest in the release pipeline |
| The current code has local and hosted deployment notes for Container Apps, not a finished App Service Kudu deployment package | Wrong hosting instructions can lead to broken Linux deployments | Add App Service-specific ZIP packaging, startup commands, build automation settings and Kudu deployment verification |

### Existing-source facts to preserve

- The source `skill-catalog.json` observed on `main` contains 13 catalogue entries.
- The source was inspected at commit `396a68da16d3b4a3629b731c119675e1def3defa` (observed 4 December 2026).
- Preserve complete skill directories, not only `SKILL.md`: include applicable `scripts/`, `references/`, `assets/`, `examples/`, `templates/`, `agents/`, `evals/`, tests and declared MCP metadata.
- Existing packages have mixed execution readiness. The marketplace must show whether a skill is instruction-only, locally executable, remotely executable through a reviewed handler, or dependent on another MCP server. Do not infer execution support from its description.

---

## 4. Product architecture and trust boundaries

```mermaid
flowchart TD
  DEV[Developer workstation] --> CLIENT[Claude Code / VS Code / MCP client]
  CLIENT -->|OAuth access token| MCP[Remote MCP service / Streamable HTTP]
  USER[Admin / Publisher / Auditor browser] --> WEB[React portal]
  WEB --> API[FastAPI control plane]
  MCP --> PDP[Policy decision service]
  API --> PDP
  PDP --> DB[(PostgreSQL / SQLite local)]
  API --> DB
  MCP --> DB
  API --> STORE[(Immutable skill and plugin artefact store)]
  MCP --> STORE
  API --> AUDIT[(Append-only audit / event outbox)]
  MCP --> AUDIT
  GHA[GitHub Actions] -->|validated release bundle| STORE
  SOURCE[Private sarveshtalele/agent-skills] -->|read-only, pinned commit| GHA
  GHA --> REPO[Private marketplace repo]
```

### Logical service boundaries

| Service | Owns | Must not own |
|---|---|---|
| Web portal | UX, forms, tables, filters, admin workflows | Authorization decisions on its own; secrets; raw token storage in browser JS |
| Control-plane API | Users, identity mapping, catalogue, grants, approval, policy, package tickets, audit queries | Unrestricted script execution |
| Policy Decision Point (PDP) | Resolve user/group/role + artifact/action + policy + expiry + environment into allow/deny/reason | UI state; mutable package files |
| Remote MCP | `tools/list`, `tools/call`, resources, prompts where approved, MCP auth | Arbitrary local filesystem writes or arbitrary shell execution |
| Tool runtime / worker | Run a specific reviewed handler with schema, timeout, limits and constrained workspace | Admin portal traffic and user database migrations |
| Package synchronizer | Read private source repo, validate and stage immutable artefacts | Running repository scripts or auto-publishing a commit |
| Installer | Download approved package, validate archive, install locally | Changing server-side access rights |

### Deployment modes

**Local development:** single developer machine; SQLite; local source clone in ignored `var/`; API and MCP run as separate processes; tools use fixture workspaces.

**Azure V1:** two Linux Web Apps under one App Service Plan (control plane + remote MCP), PostgreSQL Flexible Server, immutable identical package bundle deployed to both apps or a private Blob bundle. Both apps may share the same App Service Plan compute, but have separate hostnames, startup commands, health probes and deployment packages.

**Scale-out later:** move tool execution into isolated workers/Container Apps Jobs; use Blob for immutable artifacts; add queue/outbox processing for audit and long-running operations.

---

## 5. Catalogue model and package standards

### 5.1 Typed catalogue items

Every object has a stable ID, type, owner, lifecycle state, version and immutable revision.

| Type | Meaning | Typical actions |
|---|---|---|
| `skill` | Instruction/resource package for an AI agent | discover, read, download, install, update |
| `tool` | Callable operation exposed through MCP | discover, invoke, approve, administer |
| `plugin` | Connector integration (upstream MCP server or API connector) | discover, connect, invoke, configure, administer |
| `mcp_server` | Runtime that serves a set of tools/resources | discover, connect, health-read, administer |

Skills may reference tools or plugins, but these relations do not automatically grant permission to the referenced objects. The effective policy must permit all required parent/child actions.

### 5.2 Skill package shape

The marketplace must preserve the original source repository layout and not force all skills into one new structure:

```text
agent-skills/                         # read-only clone of private source repo
├── skill-catalog.json                # authoritative source catalogue
├── api-contract-analyzer/
│   ├── SKILL.md                      # required entry point
│   ├── scripts/                      # optional
│   ├── references/                   # optional
│   ├── assets/                       # optional
│   ├── examples/                     # optional
│   ├── templates/                    # optional
│   ├── agents/                       # optional
│   ├── evals/                        # optional
│   └── mcp.json                      # optional; dependency declaration only
└── ...
```

**Validation:** frontmatter, naming, version, relative paths, no symlink escapes, no hidden build folders, bundle file/size limits, declared dependencies, script inventory, malware/secret scan, licence/ownership metadata and source hash verification.

**Marketplace metadata lives separately** under the marketplace repo's `catalog/` directory; do not rewrite the source `SKILL.md` to inject deployment-specific policy.

### 5.3 Marketplace manifests

```text
catalog/
├── skills/<skill-id>.yaml
├── tools/<tool-id>.yaml
├── plugins/<plugin-id>.yaml
└── servers/<server-id>.yaml
```

Example skill descriptor:

```yaml
apiVersion: marketplace.agent/v1
kind: Skill
metadata:
  id: junit-generator
  displayName: JUnit Generator
  category: test-automation
  owner: platform-qe
spec:
  source:
    repository: sarveshtalele/agent-skills
    path: junit-generator
    commit: 396a68da16d3b4a3629b731c119675e1def3defa
    bundleSha256: <source-catalogue-approved-digest>
  entrypoint: SKILL.md
  execution:
    mode: instruction-and-local-assets
    handlerRef: null
  dependencies:
    tools: []
    plugins: []
  governance:
    dataClassification: internal
    risk: low
    reviewRequired: true
```

Example tool descriptor:

```yaml
apiVersion: marketplace.agent/v1
kind: Tool
metadata:
  id: junit.generate
  displayName: Generate JUnit 5 Tests
  owner: platform-qe
spec:
  serverRef: agent-skills-mcp
  handlerRef: skills_platform.handlers.junit_generator:generate
  inputSchema: schemas/tools/junit.generate.input.json
  outputSchema: schemas/tools/junit.generate.output.json
  sideEffects: workspace-write
  risk: medium
  timeoutSeconds: 30
  maxOutputBytes: 1000000
  requiredActions: [tool.invoke]
  relatedSkills: [junit-generator]
  approval: none
```

Example upstream connector descriptor:

```yaml
apiVersion: marketplace.agent/v1
kind: Plugin
metadata:
  id: approved-jira
  displayName: Jira Cloud Connector
spec:
  transport: https-mcp
  endpoint: https://jira-mcp.example.org/mcp
  allowedHosts: [jira-mcp.example.org]
  authProfileRef: secret://key-vault/jira-oauth-profile
  exposedToolAllowlist: [jira.search_issues, jira.get_issue]
  dataClassification: confidential
  risk: medium
  approvalRequired: true
```

Never put actual credentials in these manifests. `secret://...` values are references only.

### 5.4 Catalogue lifecycle

```mermaid
stateDiagram-v2
  [*] --> Draft
  Draft --> Quarantined: sync source commit
  Quarantined --> Validating: schema / hash checks
  Validating --> SecurityReview: validation passes
  Validating --> Rejected: validation fails
  SecurityReview --> PendingApproval: scans pass
  SecurityReview --> Rejected: policy violation
  PendingApproval --> Published: authorised approver signs off
  PendingApproval --> Rejected: approval denied
  Published --> Deprecated: successor release published
  Published --> Revoked: incident / kill switch
  Deprecated --> Revoked
  Rejected --> Draft: corrected source revision
```

A publish action must identify the exact source commit, bundle digest, package revision and approver. Rollback is a pointer change to a prior immutable revision, not an in-place edit.

---

## 6. Governance, identity and access-control specification

### 6.1 Roles

| Role | Responsibilities | Explicit restrictions |
|---|---|---|
| Platform Owner | Workspace configuration, role assignment, emergency controls | Cannot silently edit published artefacts without audit; break-glass must be reasoned and time-limited |
| Security Admin | Security policy, scans, secret profiles, high-risk approvals, incident revocation | Cannot grant self-execution permission by default |
| Publisher | Create/sync catalogue revisions, maintain manifests, submit releases | Cannot self-approve own high-risk release |
| Access Admin | Invite users, groups and manage entitlements | Cannot modify artefact code or secrets |
| Approver | Approve a submitted revision or temporary access request | Cannot approve a request they submitted |
| Developer | Discover/use/download only granted assets | Cannot edit global policy, user grants or connector secrets |
| Auditor | Read-only access to execution, policy and admin audit reports | No data mutation or secret reveal |
| Service Account | Non-interactive identity for a specific integration | No interactive login; only narrow assigned scopes |

The owner may combine some roles for a personal MVP, but the code must keep permission checks separate so roles can be split later.

### 6.2 Entitlement actions

Use a generic resource permission table rather than adding one boolean column for every new object type.

| Resource type | Actions to govern |
|---|---|
| Skill | `discover`, `read`, `download`, `install`, `update` |
| Tool | `discover`, `invoke`, `approve`, `administer` |
| Plugin | `discover`, `connect`, `invoke`, `configure`, `administer` |
| MCP server | `discover`, `connect`, `health.read`, `administer` |
| User/group | `read`, `invite`, `suspend`, `manage_access` |
| Audit | `read_metadata`, `read_redacted_payload`, `export` |

Entitlement record fields:

`subject_type`, `subject_id`, `resource_type`, `resource_id`, `action`, `effect` (`allow`/`deny`), `valid_from`, `valid_until`, `environment`, `conditions_json`, `granted_by`, `reason`, `approval_id`, `created_at`, `revoked_at`.

Supports grants to an individual user, group or role. Explicit deny takes precedence over allow. Expired grants are ineffective even if an old MCP client continues to display a tool.

### 6.3 Policy evaluation sequence

Every API, MCP, download and installer-ticket redemption must use the same policy service:

1. Validate access token and intended audience; map it to an active subject and tenant/workspace.
2. Validate the account and service identity are enabled.
3. Validate the object exists, is approved, published and not revoked in the active environment.
4. Validate parent chain: plugin/server/skill relationship and required dependencies.
5. Resolve role, direct user grant, group grant and environment condition.
6. Apply explicit denies before allows; default deny if no matching allow.
7. Apply global and per-object kill switches.
8. Apply data classification, risk, approval and rate-limit requirements.
9. Return `allow/deny`, stable reason code and policy version.
10. Emit a policy decision audit event regardless of allow/deny.

`tools/list` should hide tools that are not visible to that identity, but every `tools/call` must run this policy evaluation again. Do not allow an admin role to bypass global emergency disablement. Metadata access for unpublished drafts is separate from invoking them. Privileged testing requires a time-boxed break-glass entitlement with a reason and audit record.

### 6.4 Token and session design

**Local stage:** personal high-entropy API/MCP tokens, stored hashed, unique token ID, last-used time, expiry, scopes and revocation. Each developer gets their own token. Web sessions use secure cookies rather than localStorage.

**Azure stage:** Microsoft Entra ID/OIDC for browser sessions and OAuth resource-server authorization for remote HTTP MCP. Implement MCP protected-resource metadata, validate issuer, signature, audience, expiry, tenant and required scopes. Token must be intended for this MCP resource and must be sent in the Authorization header, never query parameters. Keep the local installer flow as a separate short-lived download ticket.

Scopes example:

- `marketplace.read`
- `skill.read`
- `skill.download`
- `tool.invoke`
- `plugin.connect`
- `plugin.invoke`
- `audit.read`
- `marketplace.admin`

The scope only establishes what category of operation the identity may request; artifact-level entitlement is still required.

---

## 7. Tool and plugin governance

### 7.1 Tool registry rules

A tool is publishable only when all are present:

- Immutable tool ID and semantic version.
- Owning MCP server and owning team.
- Reviewed handler reference in trusted application code.
- Input JSON Schema and output schema/contract.
- Side-effect declaration: `read-only`, `workspace-write`, `external-write`, `execute`, `admin`.
- Risk and data classification.
- Required skill/plugin dependencies.
- Timeout, max input/output, concurrency and rate limit.
- Idempotency/retry policy.
- Unit, contract, integration and negative authorization tests.
- Human approval requirement for sensitive action classes.

Do not build a generic `run_shell`, `execute_python`, `read_any_path` or arbitrary SQL tool as part of the marketplace.

### 7.2 Registering existing skill scripts

For each of the current 13 source skills:

1. Inspect actual repository files at the approved commit.
2. Record the exact script path, runtime, dependencies and CLI/argument contract.
3. Decide one mode: `instruction_only`, `local_execution`, `approved_remote_handler`, `upstream_mcp_dependency`.
4. If remote execution is desired, write a new, fixed Python adapter that invokes a specific script with fixed arguments, `shell=False`, timeout, size limits, safe workspace and restricted environment.
5. Test positive inputs, malformed inputs, path traversal, timeout, unexpected output and permission denial.
6. Publish the tool separately from the skill revision. A skill may exist without any tool.

The existing repository has mixed package readiness. Do not advertise tools for packages that only have an instruction file or a nested MCP config.

### 7.3 Plugin / connector lifecycle

1. Admin registers connector metadata and endpoint.
2. Validate HTTPS, certificate chain, host allowlist and DNS resolution.
3. Reject localhost, RFC1918, link-local, cloud metadata IPs and unapproved redirects unless private connectivity is intentionally configured.
4. Select approved authentication profile (Entra OAuth, OAuth client credentials, API key, etc.). Store secret in Key Vault or a supported secret store; the marketplace database stores only a reference.
5. Test the connector in a restricted validation environment.
6. Import the upstream tool list as a proposed snapshot; normalize tool IDs and schemas; admin approves each exposed tool.
7. Apply tool-level entitlements; do not infer access to every upstream tool from access to the connector.
8. Record connector config version and tool schema digest; require re-review when upstream schemas change.
9. Audit every upstream call, rate limit it and redact secrets from inputs/outputs.

A plugin credential is a backend credential. It must never be returned to the developer's MCP client or included in logs.

---

## 8. Full UI information architecture and screen-by-screen specifications

### 8.1 Visual system

**Design direction:** clean enterprise developer console; quiet neutral background; compact high-density tables; strong typography; accessible color contrast; subtle borders; consistent spacing. Use status colors only for meaningful security state (approved, warning, revoked, error). Avoid making every metadata field a badge.

**Global shell:** left navigation, top bar with workspace/environment selector, global search, notification center, current identity and role. Show the active environment (`LOCAL`, `DEV`, `STAGING`, `PRODUCTION`) clearly. All destructive actions require confirmation; policy/permission mutations require a reason.

**Common UI conventions:**

- Every list page supports search, filters, sorting, pagination and column selection.
- Every artifact detail page has a stable ID, version, owner, source commit, status and last-updated metadata.
- Access status uses `Allowed`, `Denied`, `Inherited`, `Expired`, `Approval required`, `Globally disabled` with an explanation on hover/click.
- Bulk changes preview the number of affected subjects and artifacts before commit.
- No secret value is shown after creation. Secrets can be rotated, not read back.
- Empty, loading, error, no-permission and stale-data states are designed explicitly.

### 8.2 Navigation by role

| Navigation group | Platform Owner | Security Admin | Publisher | Access Admin | Developer | Auditor |
|---|---:|---:|---:|---:|---:|---:|
| Overview | Yes | Yes | Yes | Yes | Yes | Yes |
| Marketplace | Manage | Review | Manage drafts | Read | Browse granted | Read |
| My Access / Requests | Yes | Yes | Yes | Yes | Yes | Read |
| Users & Groups | Manage | Read | — | Manage | — | Read |
| Access Policies | Manage | Manage | Read | Manage grants | Own access only | Read |
| Catalogue & Releases | Manage | Review | Manage | — | Browse releases | Read |
| Tool Registry | Manage | Review | Manage own tools | — | Browse allowed | Read |
| Plugin / Connector Registry | Manage | Review | Submit | — | Browse allowed | Read metadata |
| MCP Servers | Manage | Review | Read | — | Connect | Read health |
| MCP Activity | Read | Read | Own tools | Read | Own calls | Read |
| Governance Audit | Read | Read | Own changes | Own changes | — | Read |
| Security Center | Manage | Manage | View own scans | — | Read status | Read |
| Settings | Manage | Security settings | Source settings | User settings | Client config | — |

### 8.3 Screen mapping

#### Screen 01 — Sign in / First-run setup

**Route:** `/login`, `/setup`  
**Users:** all; first setup is owner-only and one-time.  
**Layout:** left product panel; right sign-in form.  
**Features:** local bootstrap account in local environment; Entra sign-in for Azure; MFA/conditional access delegated to Entra; password reset disabled when Entra-only. First owner setup must be race-safe and protected by setup secret/console bootstrap in hosted environment.  
**API:** `/auth/login`, `/auth/callback`, `/me`, `/setup/status`.  
**Success:** creates session and sends user to Overview.  
**Errors:** account disabled, tenant mismatch, expired session, first owner already provisioned, invalid OAuth state.

#### Screen 02 — Overview dashboard

**Route:** `/overview`  
**Layout:** KPI row; marketplace release status; service health; recent MCP activity; pending approvals; access anomalies.  
**KPIs:** published skills/tools/plugins, active developers, tool calls (24h), denied calls, downloads (24h), pending approvals, failed connector health checks.  
**Actions:** navigate to failed calls, approval queue, source sync or access review.  
**API:** `/dashboard/summary`, `/health/services`, `/approvals?status=pending`, `/audit/executions?limit=10`.  
**Rules:** metrics are derived from events and clearly show time window and data freshness; no fabricated “live” status when telemetry is stale.

#### Screen 03 — Marketplace discovery

**Route:** `/marketplace`  
**Tabs:** Skills | Tools | Plugins | MCP Servers.  
**Filters:** category, owner, risk, classification, runtime mode, status, version, available-to-me, installation state.  
**Card content:** name, concise description, version, publisher, type, risk, approval status, access state and supported actions.  
**Developer actions:** open details, request access, connect, download/install only if authorized.  
**Admin actions:** publish/unpublish, global MCP enable/disable, global download enable/disable, open access matrix, submit for approval.  
**API:** `GET /api/v1/catalogue?type=&q=&filters=`.  
**Important:** discovery results are filtered by identity; admin draft visibility does not imply invoke permission.

#### Screen 04 — Artifact detail

**Route:** `/marketplace/{type}/{artifactId}`  
**Tabs:** Overview | Package/Schema | Versions | Dependencies | Security | Access | Activity.  
**Skill detail:** full `SKILL.md`, resource inventory, supported local target hints, source commit/hash, scripts and dependencies.  
**Tool detail:** input/output schema, side-effect class, risk, example call, owning handler version, timeout and permissions.  
**Plugin detail:** endpoint hostname, auth profile name (never secret), exposed tools, egress policy, data classification and health.  
**MCP server detail:** URL, transport, version, tools/resources, health and auth requirements.  
**Actions:** request access, install/download, invoke in test mode (admin sandbox only), compare versions, open approval.  
**API:** `/catalogue/{id}`, `/catalogue/{id}/revisions`, `/catalogue/{id}/dependencies`, `/catalogue/{id}/access/effective`.

#### Screen 05 — My Access and Access Requests

**Route:** `/my-access`, `/access-requests`  
**Layout:** granted/denied/pending/expired tabs.  
**Rows:** artifact, type, permitted actions, source of grant (direct/group/role), expiry, grantor, reason, environment.  
**Actions:** request access with business reason and duration; cancel pending request; copy connection/install instructions; see why denied.  
**API:** `/me/entitlements`, `/access-requests`, `/access-requests/{id}/cancel`.

#### Screen 06 — Connect MCP and Local Install

**Route:** `/connect`  
**Sections:** Remote MCP endpoint and protocol; supported clients; OAuth authorization; personal client registrations; token/client revocation; local installer; current client connection status.  
**Features:** Copy config for Claude Code, VS Code/GitHub Copilot, Claude Desktop and generic MCP client; CLI installer download; choose local installation target; install/update/uninstall instructions; display token only at issuance and never again.  
**API:** `/mcp/connection-info`, `/oauth/clients`, `/tokens`, `/downloads/tickets`, `/downloads/redeem`.  
**Rule:** remote MCP may return an install ticket/command template, but only a local CLI can write files to the user's computer.

#### Screen 07 — Users and Groups

**Route:** `/admin/identities/users`, `/admin/identities/groups`  
**Users list:** identity, email, team/group, role, state, last login, last MCP activity, active grants.  
**User detail:** memberships, API/OAuth clients, active tokens, effective access, recent calls, failed policy checks.  
**Actions:** invite, suspend/reactivate, change role, add to group, revoke sessions, rotate/revoke client token.  
**Groups:** create group, add/remove members, assign baseline entitlements, view inheritance.  
**API:** `/admin/users`, `/admin/groups`, `/admin/invitations`, `/admin/users/{id}/sessions`, `/admin/users/{id}/tokens`.

#### Screen 08 — Access Matrix and Policy Inspector

**Route:** `/admin/access`  
**Layout:** filter subjects (user/group/role), artifact type and action; matrix grid with sticky labels; detail drawer shows direct and inherited grants.  
**Actions:** bulk allow/deny, set expiry, choose environment, add justification, require approval, revoke.  
**Policy simulator:** select user + artifact + action + environment and show evaluation steps with reason codes without executing the tool.  
**API:** `/admin/entitlements`, `/admin/policies/simulate`, `/admin/policies/evaluate`.  
**Controls:** deny overrides allow; expired permission clearly marked; bulk changes require a review summary and reason.

#### Screen 09 — Source Repositories and Catalogue Sync

**Route:** `/admin/catalogue/sources`  
**Features:** approved GitHub source list, branch/ref policy, pinned commit, sync history, connection identity, last successful sync.  
**Actions:** request sync by full commit SHA; compare source revisions; validate manifest; inspect added/removed/changed files; view bundle hash; stage a candidate release.  
**API:** `/admin/sources`, `/admin/catalogue/sync`, `/admin/catalogue/diff/{candidateId}`, `/admin/catalogue/validate/{candidateId}`.  
**Security:** GitHub App with read-only Contents metadata permission; no personal PAT in the App Service. Local bootstrap uses `gh auth` or a local credential helper.

#### Screen 10 — Release and Approval Center

**Route:** `/admin/releases`, `/admin/approvals`  
**Stages:** Draft → Quarantined → Validating → Security Review → Pending Approval → Published / Rejected / Revoked.  
**Features:** scan results, changed-file diff, source commit, manifest digest, artefact hashes, risk score and release notes.  
**Actions:** approve/reject with reason, require second approver for high-risk artefacts, schedule publication, rollback to prior immutable revision, emergency revoke.  
**API:** `/admin/releases`, `/admin/releases/{id}/submit`, `/admin/releases/{id}/approve`, `/admin/releases/{id}/reject`, `/admin/releases/{id}/publish`, `/admin/releases/{id}/rollback`.

#### Screen 11 — Tool Registry

**Route:** `/admin/registry/tools`  
**List columns:** tool ID, server, owner, version, risk, side effects, status, granted principals, last invocation, error rate.  
**Tool detail:** handler source reference, schema editor/viewer, contract-test status, permission policy, timeout/quotas, dependency tree, logs.  
**Actions:** create draft, validate JSON Schema, run isolated contract test, approve/publish/deprecate, set global invoke switch, edit user/group grants.  
**API:** `/admin/tools`, `/admin/tools/{id}`, `/admin/tools/{id}/validate`, `/admin/tools/{id}/test`, `/admin/tools/{id}/publish`.

#### Screen 12 — Plugin / Connector Registry

**Route:** `/admin/registry/plugins`  
**List columns:** connector, host, transport, owner, auth type, health, status, approved tools, risk.  
**Detail:** endpoint, host allowlist, OAuth/secret profile reference, data classification, egress controls, imported upstream tools, schema diffs and health checks.  
**Actions:** add endpoint, validate host, configure secret reference, test authentication, import tools, approve individual tools, revoke connector.  
**API:** `/admin/plugins`, `/admin/plugins/{id}/validate`, `/admin/plugins/{id}/health`, `/admin/plugins/{id}/tools/import`, `/admin/plugins/{id}/revoke`.

#### Screen 13 — MCP Server and Client Registry

**Route:** `/admin/mcp/servers`, `/admin/mcp/clients`  
**Server detail:** endpoint, transport, build/version, environment, health, allowed origins/hosts, auth issuer/audience, published tools/resources, rate limit, server identity.  
**Client detail:** registered client, principal, OAuth grants/scopes, client ID, last used, token revocation, config generation.  
**API:** `/admin/mcp/servers`, `/admin/mcp/clients`, `/admin/mcp/health`, `/admin/mcp/policies`.

#### Screen 14 — MCP Execution Logs

**Route:** `/admin/observability/executions`  
**Filters:** date range, user, group, client ID, MCP server, method, tool, plugin, skill, outcome, policy decision, trace ID.  
**Table:** timestamp, principal, tool, artefact version, decision, status, duration, client, trace ID.  
**Detail drawer:** auth claims (redacted), policy path/reason, safe input digest, redacted arguments summary, output bytes, error code, duration, correlated trace and artifact pointer.  
**Actions:** export redacted data, open trace, block principal/tool, create incident.  
**API:** `/admin/logs/executions`, `/admin/logs/executions/{eventId}`, `/admin/traces/{traceId}`.

#### Screen 15 — Governance Audit

**Route:** `/admin/audit`  
**Events:** invitations, role changes, entitlement grants/revocations, token rotation, policy changes, source sync, release approval, publish/rollback, connector config changes and security actions.  
**Columns:** actor, action, target, before/after diff (redacted), reason, approval, timestamp, request ID.  
**Controls:** append-only application access, export, retention and auditor access. No edit/delete from UI.

#### Screen 16 — Security Center

**Route:** `/admin/security`  
**Views:** package scan queue, dependency vulnerabilities, secret scan, suspicious skill patterns, unsigned/unverified artefacts, connector endpoint risk, token anomalies and policy denials.  
**Actions:** quarantine, revoke, rotate, block host, initiate re-scan, create remediation issue.  
**API:** `/admin/security/scans`, `/admin/security/findings`, `/admin/security/incidents`, `/admin/security/revoke`.

#### Screen 17 — Settings and Platform Health

**Route:** `/admin/settings`, `/admin/health`  
**Sections:** environment, app/API URL, MCP URL, database readiness, migration version, skill store revision, GitHub connection, Entra/OIDC configuration, Key Vault profile references, audit retention, rate limits, CORS origins, Host allowlist, health probes and feature kill switches.  
**Rules:** secret values are write-only; show only reference name, last rotated and health. Environment-specific settings cannot accidentally be changed from the wrong environment.

### 8.4 Screen transition map

```mermaid
flowchart TD
  LOGIN[Sign in / First-run] --> HOME[Overview]
  HOME --> MARKET[Marketplace]
  MARKET --> DETAIL[Artifact Detail]
  DETAIL --> ACCESS[My Access / Request Access]
  DETAIL --> CONNECT[Connect MCP / Install]
  HOME --> USERS[Users & Groups]
  USERS --> MATRIX[Access Matrix]
  HOME --> SOURCES[Source Sync]
  SOURCES --> RELEASE[Release & Approval]
  RELEASE --> TOOL[Tool Registry]
  RELEASE --> PLUGIN[Plugin Registry]
  TOOL --> MCPREG[MCP Server Registry]
  PLUGIN --> MCPREG
  HOME --> EXEC[MCP Execution Logs]
  EXEC --> TRACE[Trace Detail]
  HOME --> AUDIT[Governance Audit]
  HOME --> SEC[Security Center]
  HOME --> SETTINGS[Settings / Health]
```

---

## 9. API and MCP contract map

### Protocol compatibility target

Use the current stable MCP specification revision selected by the pinned SDK and verified client matrix. As of this plan date, the published `2026-07-28` specification is the newest revision found in the official protocol repository. It changes Streamable HTTP behavior (including session/GET endpoint expectations) and updates OAuth client/resource discovery. Pin the SDK, document the negotiated protocol versions and run compatibility tests against Claude Code, VS Code/GitHub Copilot and Claude Desktop versions actually used by the team. Do not hard-code assumptions from older HTTP+SSE examples.


### 9.1 REST API groups

| Group | Representative endpoints | Purpose |
|---|---|---|
| Auth | `POST /api/v1/auth/login`, `GET /api/v1/me`, OIDC callback | User identity/session |
| Marketplace | `GET /api/v1/catalogue`, `GET /api/v1/artifacts/{id}` | Discovery and detail |
| Entitlements | `GET /api/v1/me/access`, `POST /api/v1/access-requests` | Developer access view/request |
| Admin identity | `/api/v1/admin/users`, `/groups`, `/invitations` | User/group governance |
| Admin policy | `/api/v1/admin/entitlements`, `/policies/simulate` | Access management |
| Source/catalogue | `/api/v1/admin/sources`, `/sync`, `/diff`, `/validate` | Source lifecycle |
| Releases | `/api/v1/admin/releases`, `/approve`, `/publish`, `/rollback` | Approval and immutable release |
| Tools | `/api/v1/admin/tools` | Tool registry |
| Plugins | `/api/v1/admin/plugins` | Upstream connectors |
| MCP | `/api/v1/admin/mcp/servers`, `/clients` | MCP infrastructure |
| Downloads | `/api/v1/downloads/tickets`, `POST /api/v1/downloads/redeem` | Local installer package delivery |
| Logs | `/api/v1/admin/logs/executions`, `/api/v1/admin/audit` | Execution and admin events |
| Health | `/healthz`, `/readyz`, `/api/v1/admin/health` | Liveness/readiness |

All admin endpoints require an admin permission—not just a generic authenticated role. Every write requires a request ID, actor, reason, and audit event.

### 9.2 Remote MCP tools

**Platform tools** (small and stable):

- `marketplace.search` — list only discoverable artefacts.
- `marketplace.describe` — read detail allowed by policy.
- `marketplace.my_access` — inspect the caller's effective grants and denial reasons.
- `skills.read_instructions` — read a granted skill's `SKILL.md`.
- `skills.list_resources` / `skills.read_resource` — read granted package resources.
- `skills.request_download` — create a short-lived, one-use ticket; does not write to local disk.

**Governed tools:** Each approved callable tool has its own stable MCP tool ID and JSON Schema, e.g. `junit.generate`, `requirements.analyze`, `api_contract.validate`. They appear in `tools/list` only for authorized callers. Every call checks `tool.invoke` on that exact tool and any required parent skill/plugin/server.

**Upstream plugin tools:** Expose only admin-approved upstream tool snapshots, namespaced by connector ID, with independent tool permission checks. Do not blindly proxy every upstream `tools/list` result.

**MCP resources/prompts:** Publish only explicitly approved resources/prompts. Apply read entitlements and data classification checks.

---

## 10. End-to-end workflow maps

### 10.1 Admin publishes a new skill revision

```mermaid
sequenceDiagram
  actor Admin
  participant UI as Marketplace Portal
  participant API as Control Plane
  participant GH as Private Skills Repo
  participant SCAN as Validation / Security Pipeline
  participant DB as PostgreSQL
  participant STORE as Immutable Package Store
  Admin->>UI: Select source + full commit SHA
  UI->>API: Request sync
  API->>GH: Read-only fetch pinned commit
  GH-->>API: Catalogue + complete package tree
  API->>SCAN: Validate manifest, hashes, paths, secrets and policy
  SCAN-->>API: Findings + package digest
  API->>DB: Save quarantined revision and scan records
  UI-->>Admin: Source diff and release review
  Admin->>UI: Approve (reason + optional second approver)
  UI->>API: Approve exact revision
  API->>STORE: Publish immutable bundle
  API->>DB: Mark published revision + record approval audit
  API-->>UI: Release ID, digest and status
```

**Failure paths:** invalid source/hash → quarantine/reject; security finding → remediation required; approver is author → reject approval; bundle publish fails → leave DB in pending state and reconcile with idempotent release operation.

### 10.2 Admin grants access to a user for a tool and skill

1. Admin opens Users & Groups and selects a user/group.
2. Opens Access Matrix and filters to `skill`, `tool`, `plugin` or `mcp_server`.
3. Selects exact actions (`discover`, `read`, `invoke`, `download`, etc.), environment and expiry.
4. Adds reason and ticket reference; high-risk access creates an approval request.
5. PDP previews the effective policy and identifies inherited grants/explicit denies.
6. Admin submits; API writes entitlement and immutable audit event in one transaction.
7. Cache invalidation event is emitted; remote MCP refreshes authorization state.
8. Developer sees the new grant in My Access. MCP `tools/list` may now advertise the tool.
9. Actual `tools/call` still re-checks access. A revoked grant blocks the next call even if the client has cached the old tool list.

### 10.3 Developer uses a remote MCP tool

```mermaid
sequenceDiagram
  actor Dev as Developer's MCP Client
  participant MCP as Remote MCP
  participant ID as Entra / Token Validator
  participant PDP as Policy Engine
  participant DB as PostgreSQL
  participant RUN as Approved Tool Handler
  participant LOG as Audit / OTel
  Dev->>MCP: tools/call + Bearer access token
  MCP->>ID: Validate issuer, audience, scope, expiry
  ID-->>MCP: Authenticated subject/client
  MCP->>PDP: Check tool + parent resource + environment
  PDP->>DB: Resolve role, group, grants, denies, kill switches
  DB-->>PDP: Effective policy
  PDP-->>MCP: Allow/deny + reason code
  MCP->>LOG: Record decision/start event
  alt Allowed
    MCP->>RUN: Execute fixed handler in constrained runtime
    RUN-->>MCP: Result or structured error
    MCP->>LOG: Record end, duration, status, output digest
    MCP-->>Dev: Tool result
  else Denied
    MCP->>LOG: Record denied invocation
    MCP-->>Dev: Permission error with safe reason
  end
```

### 10.4 Developer downloads and installs a skill locally

1. Developer signs into portal and opens Skill Detail.
2. UI verifies `skill.download` and shows the granted revision/hash.
3. Developer clicks Install; API creates one-use ticket or issues a ticket through MCP.
4. Developer runs the local `agent-skills install` CLI or supported installer command.
5. Installer POSTs the ticket, server re-checks active account and current grant, atomically consumes ticket and streams the exact immutable package.
6. Installer validates ZIP path, symlink, size, file count, digest, version and manifest.
7. Installer writes to selected target via safe temporary directory + atomic rename; backup on update; no overwrite without explicit flag.
8. Installer records a local install receipt (package ID, revision, hash, time, target) without writing secrets.
9. Server records download authorization and redemption. Revocation blocks subsequent install/update; it cannot erase already installed copies.

### 10.5 Admin revokes access during an active MCP session

- Admin revokes grant or activates global kill switch.
- API commits policy change and audit event.
- PDP cache invalidates; if cache invalidation delivery fails, short TTL remains the upper bound for stale policy.
- Every call checks current policy; if the MCP server is configured with a cache, invocation-time policy must refresh after expiry and on revocation events.
- Existing in-flight calls follow an explicit policy: stop if the tool supports safe cancellation; otherwise record in-flight-at-revocation and let bounded operation finish. Never imply cancellation if it cannot be guaranteed.

---

## 11. Database and event model

Use PostgreSQL for shared environments and Alembic for versioned schema migrations. SQLite is an adapter for local basic tests, not the production source of truth.

### Core relational tables

| Table | Key fields / purpose |
|---|---|
| `tenants` | workspace identity, slug, status, settings |
| `subjects` | human/service identities, external identity issuer + subject ID, status |
| `memberships` | subject ↔ tenant, team and role memberships |
| `groups`, `group_members` | team/group inheritance |
| `roles`, `role_permissions` | named role capabilities |
| `web_sessions` | hashed session ID, expiry, revocation, device metadata |
| `oauth_clients` | client identity, redirect URIs, allowed grants/scopes |
| `access_tokens` | token hash/JTI, subject, client, scopes, audience, issued/expiry/revoked/last-used |
| `artifacts` | typed root objects (skill/tool/plugin/mcp_server) |
| `artifact_revisions` | immutable version, source commit, digest, manifest, approval and status |
| `artifact_relations` | skill-tool/plugin/server dependency graph |
| `tool_contracts` | JSON schemas, handler refs, side effects, limits and risk |
| `plugin_connections` | endpoint, approved hosts, auth profile ref and connector config version |
| `plugin_tool_snapshots` | upstream tool names, schemas, source digest, approval state |
| `entitlements` | subject/resource/action/effect/conditions/expiry/grantor/reason |
| `access_requests` | requested action, reason, duration, approver and decision |
| `approvals` | approver, change digest, decision and timestamps |
| `catalogue_sources`, `sync_runs` | source repo, pinned ref, status, sync logs |
| `security_scans`, `security_findings` | scanner version, input digest, finding severity, result |
| `download_tickets` | hashed ticket, subject, artifact revision, expiry, consumed time |
| `mcp_execution_events` | each MCP request/tool call/resource read, decision, trace and outcome |
| `admin_audit_events` | append-only policy/config/identity/release changes |
| `outbox_events` | reliable dispatch of revocation/cache invalidation/telemetry events |
| `rate_limit_buckets`, `usage_counters` | quotas, request counts, concurrency and cost/usage data |

### Execution event minimum fields

`event_id`, `tenant_id`, `subject_id`, `client_id`, `mcp_server_id`, `mcp_method`, `mcp_session_hash`, `artifact_type`, `artifact_id`, `artifact_revision_id`, `tool_id`, `trace_id`, `request_id`, `policy_decision`, `policy_reason`, `outcome`, `error_code`, `started_at`, `completed_at`, `duration_ms`, `input_digest`, `redacted_input_summary`, `output_bytes`, `artifact_pointer`, `environment`.

### Admin audit minimum fields

`event_id`, `tenant_id`, `actor_id`, `actor_role`, `action`, `target_type`, `target_id`, `before_state_redacted`, `after_state_redacted`, `reason`, `approval_id`, `request_id`, `source_ip_if_permitted`, `created_at`.

### Data safety

- Never record bearer tokens, cookies, authorization headers, API keys, private keys or raw connector secrets.
- Do not record complete prompts, tool inputs or outputs by default. Use input/output digests and redacted summaries; optional payload capture must be opt-in, encrypted, access-controlled and short-lived.
- Audit rows are append-only for application roles; retention and export are controlled.
- Use database transactions for entitlement + audit + outbox write.
- Add indexes on tenant/time, subject/time, tool/time, trace ID, decision/outcome and artifact revision.

---

## 12. GitHub repository setup and first delivery

### 12.1 Repository decision

Create a separate **private** repository: `sarveshtalele/agent-skills-marketplace`.

Keep `sarveshtalele/agent-skills` separate as the source of skill packages. Do not merge the product code and the private skill content into one source repository. The marketplace code should refer to a private source repo/ref through configuration and an approved sync workflow.

### 12.2 Repository tree

```text
agent-skills-marketplace/
├── .github/
│   ├── CODEOWNERS
│   ├── dependabot.yml
│   ├── pull_request_template.md
│   └── workflows/
│       ├── ci.yml
│       ├── security.yml
│       ├── catalogue-validate.yml
│       └── release-artifacts.yml
├── apps/
│   ├── control-plane/                # FastAPI entrypoint/static portal mounting
│   ├── remote-mcp/                    # Streamable HTTP entrypoint
│   └── web/                           # React app (can be built into control plane)
├── src/marketplace/
│   ├── domain/                        # artefacts, policies, roles, approvals
│   ├── application/                   # use cases and services
│   ├── api/                           # REST routes and schemas
│   ├── auth/                          # local dev + Entra/OAuth adapters
│   ├── policy/                        # PDP and policy simulator
│   ├── catalogue/                     # source sync, validation, revisions
│   ├── mcp/                           # MCP transport, discovery, invocation
│   ├── tools/                         # reviewed handler registry
│   ├── plugins/                       # upstream connector adapters
│   ├── downloads/                     # ticket and package generation
│   ├── audit/                         # execution/admin event contracts
│   └── infrastructure/                # DB, blob, Key Vault, OTel adapters
├── catalog/
│   ├── skills/
│   ├── tools/
│   ├── plugins/
│   └── servers/
├── schemas/
│   ├── artefacts/
│   └── tools/
├── frontend/
│   ├── src/app/
│   ├── src/features/
│   ├── src/components/
│   ├── src/api/
│   └── tests/
├── migrations/                        # Alembic
├── scripts/
│   ├── sync_skills.py
│   ├── validate_catalogue.py
│   ├── build_bundle.py
│   ├── package_appservice_zip.py
│   └── local_smoke_test.py
├── deploy/
│   └── azure-app-service/
│       ├── api-startup.sh
│       ├── mcp-startup.sh
│       ├── appsettings.example.json
│       └── KUDU-ZIP-DEPLOY.md
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── contract/
│   ├── security/
│   ├── e2e/
│   └── fixtures/
├── docs/
│   ├── ARCHITECTURE.md
│   ├── UI-SPEC.md
│   ├── GOVERNANCE.md
│   ├── DATA-MODEL.md
│   ├── LOCAL-SETUP.md
│   ├── OPERATIONS.md
│   └── ADR/
├── .env.example
├── .gitignore
├── pyproject.toml
├── uv.lock
├── requirements.txt                 # exported/pinned for App Service Oryx build
├── Dockerfile                       # optional local/container reference
├── docker-compose.yml               # local PostgreSQL + services
└── README.md
```

### 12.3 GitHub setup sequence

1. Create the new private repository; set description, topics and default branch `main`.
2. Push the marketplace product code, not private skill data, local `.env`, tokens, database or generated bundle cache.
3. Add `.gitignore` for `.env*` (except `.env.example`), `.venv`, `node_modules`, `data/`, `var/`, generated packages, logs, keys and local SQLite DB.
4. Add `CODEOWNERS` for backend/security, frontend, catalogue manifests and deployment files.
5. Set `main` as protected by a ruleset where the subscription supports it. Require CI success and owner review. Confirm the plan supports protections for private repositories before relying on required reviewers or protected deployment environments; GitHub documents private-repository environment restrictions by plan.
6. Generate and commit `uv.lock` and `frontend/package-lock.json` before enabling locked CI installs (`uv lock`, then `npm --prefix frontend install --package-lock-only`). Add CI for Python tests/lint, frontend tests/build, PostgreSQL integration, MCP contract tests, schema validation and package integrity tests.
7. Add Dependabot for Python/npm/GitHub Actions dependencies; add secret scanning and CodeQL/SAST where available.
8. Add release workflow that builds immutable ZIP artifacts, creates SHA-256 checksums and an SBOM, and attaches them to a tagged GitHub Release.
9. Do not add Azure deployment jobs in this stage. GitHub is the source/CI/artifact origin only.
10. Use a read-only GitHub App installation token for automated access to `agent-skills`; local developer sync uses `gh auth login` and `gh auth setup-git`.

### 12.4 GitHub workflow gates

**Pull request CI:**

- Python: `uv sync --locked --extra dev`, Ruff, type checks, unit tests.
- Frontend: `npm ci`, lint, component tests and production build.
- Database: apply Alembic migrations to PostgreSQL service and run DB integration tests.
- MCP: pin the SDK and supported protocol versions; test initialize/handshake, `tools/list`, resource calls, `tools/call`, OAuth discovery, auth and error contracts. The current protocol revision includes Streamable HTTP changes, so test both target clients and SDK behavior rather than assuming older session/SSE behavior. Do not silently skip MCP tests in CI.
- Security: secret scan, dependency scan, static analysis, package-path/archive security checks.
- Governance: manifest schema, role permission matrix, policy simulation and audit assertions.

**Release build:** create versioned control-plane and MCP ZIPs (or one shared artifact with separate startup commands), include frontend `dist`, pin package bundle digest, produce `SHA256SUMS`, SPDX/CycloneDX SBOM and release notes. Use immutable release tags.

**No production deployment:** until the Azure phase is explicitly approved.

### 12.5 GitHub initial push commands

Run in the prepared local project directory:

```bash
git init
git add .
git status --short
git diff --cached --check
# Confirm .env, data/, tokens, SQLite DB, private skill bundle are NOT staged.
git commit -m "feat: governed agent skills marketplace"
git branch -M main
gh auth login
gh repo create sarveshtalele/agent-skills-marketplace --private --source . --remote origin --push
```

If the repository has already been created, use `git remote add origin ...` and `git push -u origin main` instead of `gh repo create`.

---

## 13. Local development and test plan

### 13.1 Prerequisites

- Python 3.12/3.13 as pinned by the project and supported by its dependencies.
- `uv`, Node.js LTS + npm, Git, GitHub CLI.
- Docker Desktop / Docker Engine for PostgreSQL integration tests.
- Access to the private `sarveshtalele/agent-skills` repository.
- Optional MCP clients: Claude Code, VS Code/GitHub Copilot, Claude Desktop.

### 13.2 Local start sequence

```bash
# 1. Clone the marketplace code from GitHub
gh repo clone sarveshtalele/agent-skills-marketplace
cd agent-skills-marketplace

# 2. Authenticate to private skills source
gh auth login
gh auth setup-git

# 3. Install locked Python and frontend dependencies
uv sync --locked --extra dev
npm --prefix frontend ci

# 4. Create local environment
cp .env.example .env
# Set local SQLite, local API/MCP ports, private source URL and pinned full commit SHA.

# 5. Sync and verify the approved skill snapshot
uv run python scripts/sync_skills.py --ref 396a68da16d3b4a3629b731c119675e1def3defa
uv run python scripts/validate_catalogue.py

# 6. Build React portal
npm --prefix frontend run build

# 7. Start control plane and MCP in separate terminals
uv run agent-skills-api
uv run agent-skills-mcp-remote
```

Open `http://127.0.0.1:8765`; connect to `http://127.0.0.1:8766/mcp` using local development credentials. Keep `.env`, `data/` and the synced skill clone out of Git.

### 13.3 Test layers and acceptance cases

| Layer | Required tests |
|---|---|
| Unit | policy resolver, schema validator, manifest parser, bundle hashing, ticket generator, token hash/expiry |
| DB integration | SQLite and PostgreSQL; migrations up/down; transaction rollback; unique constraints; concurrency |
| API integration | bootstrap race; login/logout; invitations; grants/revokes; access-request approval; pagination; validation |
| MCP contract | handshake; `tools/list`; tool call; resources list/read; error codes; multiple clients; stateless/session compatibility |
| Authorization | every resource/action combination; direct/group/role grants; explicit deny; expired grants; global kill switch; disabled user |
| Download | single-use ticket; replay rejection; ticket expiry; revocation after issue; ZIP traversal; symlink; wrong digest; overwrite safety |
| Tool safety | shell injection; path traversal; timeout; resource cap; untrusted workspace; output size; network egress restriction |
| Plugin security | SSRF addresses; redirects; DNS rebinding; invalid TLS; secret redaction; unapproved upstream tools |
| Audit | allowed/denied/error invocations; admin before/after; audit transaction failure; trace correlation; no token in logs |
| Frontend | admin/developer/auditor navigation; empty/loading/error states; role guards; keyboard navigation; responsive UI |
| E2E | publish skill → grant user → client sees tool → call succeeds → revoke → next call denied → audit shows complete trace |

### 13.4 Required local acceptance scenarios

1. Fresh install can create only one initial owner, even if setup requests run concurrently.
2. Developer with no grants sees no private artefacts and cannot call a hidden tool directly.
3. Developer with `discover` but without `read` can see catalogue metadata only, not private package resources.
4. Developer with `skill.read` but no `skill.download` can read allowed instructions but cannot redeem a package ticket.
5. Download-only user cannot read/use the skill through MCP.
6. Tool A is callable while Tool B within the same plugin is denied.
7. Access through a group grant works; an explicit user deny overrides it.
8. Expired grant and deactivated user are denied immediately.
9. Unpublished or revoked revision cannot be invoked or downloaded; emergency kill switch blocks in-flight next-call attempts.
10. Stale MCP `tools/list` cache does not bypass `tools/call` authorization.
11. Ticket is single-use, time-limited and revalidated at redemption.
12. Malicious ZIP/path/symlink fails install without writing outside destination.
13. Connector cannot call localhost, cloud metadata or unapproved private endpoints.
14. Tool failures, permission denials and successful calls each produce a traceable audit event.
15. UI never exposes token/secret after issuance and no secret appears in browser storage, API logs or audit rows.
16. API and MCP service read the same bundle digest and database policy.

### 13.5 Test exit criteria

- No failing tests; no skipped required MCP integration tests in CI.
- Zero critical/high exploitable security findings without accepted remediation.
- 100% pass for policy matrix and revocation tests.
- Every published tool has schema + contract tests + owner + version + side-effect declaration.
- Every download verifies version and digest.
- Every admin mutation and every MCP call path is auditable.
- Local README quick start works from a clean GitHub clone on macOS and Windows (PowerShell script), not only from the original developer folder.

---

## 14. Azure App Service migration: Kudu ZIP Deploy path

This is a later deployment phase. Do not add live Azure resources or secrets during the GitHub/local phase.

### 14.1 Topology

| Azure resource | Responsibility |
|---|---|
| App Service Plan (Linux) | Shared compute plan |
| Web App A — `agent-skills-portal` | React static build + FastAPI control plane |
| Web App B — `agent-skills-mcp` | Remote Streamable HTTP MCP service |
| Azure Database for PostgreSQL Flexible Server | Shared transactional state, permissions, tickets and audit |
| Azure Key Vault | GitHub source access, connector secret references and other secrets |
| Azure Blob Storage (recommended when bundle grows) | Immutable skill package revisions |
| Application Insights / Log Analytics | Health, traces, metrics and operational logs |

Use two Web Apps so the MCP endpoint can have its own hostname, startup command, auth audience, rate limits and deployment/health lifecycle. They can share one App Service Plan but must not assume they share a local filesystem. For a small initial test, one Web App can mount both API and MCP ASGI routes in a single process, but the current project has separate entrypoints, so two apps are the clean migration path.

### 14.2 App Service ZIP package rules

- Build React before packaging; include `frontend/dist` in the portal ZIP.
- Include the Python application code, locked project/dependency metadata and required runtime files.
- Include the exact same immutable skill bundle in both ZIPs for a first deployment **or** use Blob with managed identity. Never sync the mutable `main` branch independently at app startup.
- Create the ZIP from the **contents** of each deployment root. Do not include an extra top-level project directory.
- Use `SCM_DO_BUILD_DURING_DEPLOYMENT=true` for Python ZIP deployment build automation, and include the dependency declarations (`requirements.txt`, `pyproject.toml` or `setup.py`) in the package. Pin dependencies and test Oryx output.
- Python App Service does not support `WEBSITE_RUN_FROM_PACKAGE` / run-from-package. Use normal ZIP Deploy extraction with Python build automation.
- On App Service Linux, the **Kudu Zip Push Deploy browser UI is not supported**. Use `az webapp deploy` or the Kudu ZIP Deploy API.
- Do not put database files, uploaded package cache or transient state under the deployment directory. Use PostgreSQL and durable storage.

### 14.3 Create the ZIP artifacts locally

Implement and test a script such as:

```bash
# Build UI and export pinned runtime requirements
npm --prefix frontend ci
npm --prefix frontend run build
uv export --locked --no-dev --extra azure --format requirements-txt -o requirements.txt

# Build exact immutable skills bundle from approved source commit
uv run python scripts/build_bundle.py \
  --source ./var/skills/agent-skills \
  --commit 396a68da16d3b4a3629b731c119675e1def3defa \
  --output ./build/skill-bundle

# Package API and MCP app roots separately; root of ZIP is app root
python scripts/package_appservice_zip.py --target api --output build/portal.zip
python scripts/package_appservice_zip.py --target mcp --output build/mcp.zip
sha256sum build/portal.zip build/mcp.zip > build/SHA256SUMS
```

The packaging script must reject `.env`, `.git`, private keys, `.venv`, `node_modules`, local SQLite databases, test credentials and non-approved files. It must assert that both packages include the same `bundle-manifest.json` digest.

### 14.4 Create and configure Web Apps

Create two Linux Web Apps on the same App Service Plan and supported Python runtime. Check currently supported runtime versions with:

```bash
az webapp list-runtimes --os linux | grep PYTHON
```

Example environment settings (values are placeholders and must be supplied securely):

```bash
az webapp config appsettings set \
  --resource-group <RESOURCE_GROUP> \
  --name <PORTAL_APP> \
  --settings \
    SCM_DO_BUILD_DURING_DEPLOYMENT=true \
    SKILLS_PLATFORM_DATABASE_URL='<POSTGRES_URL>' \
    SKILLS_PLATFORM_DATABASE_AUTH=entra \
    SKILLS_PLATFORM_PORT=8000 \
    SKILLS_PLATFORM_PUBLIC_BASE_URL='https://<PORTAL_HOST>' \
    SKILLS_PLATFORM_SKILLS_DIR='/home/site/wwwroot/skill-bundle/agent-skills'

az webapp config appsettings set \
  --resource-group <RESOURCE_GROUP> \
  --name <MCP_APP> \
  --settings \
    SCM_DO_BUILD_DURING_DEPLOYMENT=true \
    SKILLS_PLATFORM_DATABASE_URL='<POSTGRES_URL>' \
    SKILLS_PLATFORM_DATABASE_AUTH=entra \
    SKILLS_PLATFORM_REMOTE_MCP_PORT=8000 \
    SKILLS_PLATFORM_REMOTE_MCP_URL='https://<MCP_HOST>/mcp' \
    SKILLS_PLATFORM_REMOTE_MCP_ALLOWED_HOSTS='<MCP_HOST>,<MCP_HOST>:*' \
    SKILLS_PLATFORM_SKILLS_DIR='/home/site/wwwroot/skill-bundle/agent-skills'
```

Use Managed Identity for PostgreSQL access where supported by the configured database identity. Create the database principal and grant the needed SQL privileges; enabling Managed Identity alone does not create database permissions. Store remaining secrets in Key Vault and use Key Vault references or managed-identity retrieval. Avoid password connection strings if Entra auth is available and validated.

### 14.5 Startup commands

The portal Web App must start the FastAPI app and serve the built React SPA from the same origin. The MCP Web App starts the Streamable HTTP ASGI app. Use the project's supported entrypoints after checking App Service's `PORT` behavior and the runtime version. For example:

```bash
# Portal startup (adapt module/port to the final app factory)
python -m uvicorn skills_platform.api:app --host 0.0.0.0 --port 8000

# MCP startup (use the packaged console entrypoint or a dedicated startup module)
python -m skills_platform.appservice_mcp --host 0.0.0.0 --port 8000
```

Do not assume that `uv` is installed globally in the built-in App Service image. Either install the project as part of Oryx build and call its installed entrypoint, or ship an explicit, tested startup module. The current `agent-skills-mcp-remote` script calls `uvicorn.run(build_asgi_app(), ...)`; add a `python -m` wrapper / App Service startup module or invoke the installed console script through the app virtual environment.

### 14.6 Kudu ZIP Deploy commands

**Recommended CLI path** (uses the Kudu publish API underneath):

```bash
az login
az account set --subscription <SUBSCRIPTION_ID>

az webapp deploy \
  --resource-group <RESOURCE_GROUP> \
  --name <PORTAL_APP> \
  --src-path build/portal.zip \
  --type zip

az webapp deploy \
  --resource-group <RESOURCE_GROUP> \
  --name <MCP_APP> \
  --src-path build/mcp.zip \
  --type zip
```

**Direct Kudu API path** (use only when required; deployment credentials must be protected):

```bash
curl -X POST \
  -H 'Content-Type: application/zip' \
  -u '<SCM_DEPLOY_USER>' \
  --data-binary @build/portal.zip \
  'https://<PORTAL_APP>.scm.azurewebsites.net/api/zipdeploy'
```

Use App Service's deployment credentials / configured publishing auth, restrict SCM access, and never place credentials in source code or shared logs. Prefer GitHub Actions with federated OpenID Connect to deploy artifacts once the Azure phase is approved; avoid long-lived publish-profile secrets where possible.

### 14.7 Verify after ZIP Deploy

1. Check Kudu deployment logs and confirm ZIP deployment succeeded.
2. Check App Service log stream and Oryx build output; confirm the Python virtual environment and dependencies installed.
3. Verify `/healthz` and `/readyz` separately on both apps.
4. Verify portal SPA routing and static assets after browser refresh on a deep link.
5. Verify the API and MCP process use the exact same PostgreSQL database and package bundle digest.
6. Verify Entra issuer/audience/scope, allowed Host and Origin, HTTPS, CORS and rate limiting.
7. Connect Claude Code/VS Code/Claude Desktop to the remote MCP endpoint and run `initialize`, `tools/list`, an authorized call and a denied call.
8. Revoke user access in the portal and verify the next MCP call is denied.
9. Verify logs have matching trace/request IDs and no secrets.
10. Test rollback by redeploying the previous known-good ZIP and running migrations safely.

---

## 15. Release phases, dependencies and exit gates

| Phase | Work | Exit gate |
|---|---|---|
| 0 — Scope freeze | Confirm object types, roles, local auth, Entra target and App Service deployment shape | Signed product decisions / ADRs |
| 1 — GitHub foundation | Create private repo, tree, locks, workflows, code owners, security settings | Push succeeds; clean clone; CI green |
| 2 — Domain and DB | Typed artefacts, Alembic, subjects/groups/roles, generic entitlements, audit/outbox | SQLite + PostgreSQL migration and integration tests green |
| 3 — Catalogue governance | Private repo sync, pinned SHA, schema validation, quarantine, scans, approval, immutable releases | 13 current catalogue entries validate; publish/rollback works |
| 4 — Policy and identity | PDP, action matrix, group inheritance, deny precedence, token/client lifecycle | Full policy matrix passes |
| 5 — MCP/tool runtime | Streamable HTTP, OAuth path, filtered `tools/list`, per-call checks, reviewed tool handlers | MCP protocol and security tests pass |
| 6 — Plugin registry | Approved endpoints, secret refs, SSRF guard, tool snapshot import, per-tool grants | Connector security tests pass |
| 7 — Portal UI | All screens in Section 8; role-specific UX and audit views | UI flows pass E2E and accessibility checks |
| 8 — Local acceptance | Fresh-clone startup, fixtures, PostgreSQL mode, client connection, installer | All local acceptance criteria pass |
| 9 — Release packaging | Reproducible API/MCP ZIPs, package hash, SBOM, release artifact | ZIP contents and hashes verified; no secrets |
| 10 — Azure App Service | Provision apps/DB/identity/storage, Kudu ZIP deploy and smoke tests | Hosted security and rollback checklist passes |

### Recommended implementation sequence inside the codebase

Build the policy/data model before adding more UI toggles. Otherwise the frontend will display permissions that the backend cannot enforce. Recommended order:

1. Domain types and policy matrix.
2. Database migrations and repository layer.
3. API + PDP with integration tests.
4. Catalogue sync and release workflow.
5. MCP tool registry and request instrumentation.
6. Plugin connector subsystem.
7. Frontend screens mapped to stable API contracts.
8. Local installer and client config generation.
9. App Service packager and deployment docs.

---

## 16. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Skill instruction can request dangerous actions | Package scan, content review, risk label, no automatic execution, least-privilege AI client and user approval |
| Remote handler executes unsafe code | No generic shell tool; fixed adapters; isolated worker for higher-risk execution; strict timeout/workspace/network limits |
| Stale MCP tool list after revocation | Enforce policy on every call; short cache TTL; revocation invalidation event |
| Plugin endpoint is used for SSRF | Admin-only endpoint registration; DNS/IP and redirect validation; egress allowlist; no metadata/private IPs by default |
| Connector secrets are leaked through tools/logs | Key Vault references, no secret values in portal/API responses, log redaction, OAuth token exchange and scope restriction |
| Private skill repository credential leaks | Read-only GitHub App; short-lived installation token; no PAT in image, env dump or Git history |
| Skill source changes after approval | Pin full commit SHA, verify bundle hash, immutable revision and signed release manifest |
| Audit log tampering or gaps | Append-only DB role; transactional outbox; independent App Insights/Log Analytics export; periodic integrity checks |
| App Service instances have different skill packages | Immutable bundle digest assertion or shared Blob store; deployment readiness fails on mismatch |
| ZIP package has nested directory and app fails to start | Build archive from deployment root contents; inspect ZIP root and smoke-test locally |
| Python ZIP Deploy does not install dependencies | Enable build automation and include `requirements.txt`/`pyproject.toml`; verify Oryx logs; never assume run-from-package works for Python |
| App Service Linux Kudu UI is unavailable | Use `az webapp deploy` / Kudu ZIP Deploy API rather than Zip Push Deploy browser UI |
| Existing downloaded local skill survives revocation | Clearly disclose; block future downloads/remote access; optional device-management/uninstall agent later |
| Private GitHub plan lacks required branch/environment protection feature | Check plan entitlements; owner review and CI gate minimum; upgrade only if protected private deployments are required |

---

## 17. Definition of done

The marketplace is considered complete for V1 only when:

- It has dedicated Skill, Tool, Plugin and MCP Server catalogue types.
- Admin can publish/unpublish, approve, revoke and roll back immutable revisions.
- Admin can grant/revoke every relevant action for each user and group at artefact level.
- Developers can see only discoverable items, invoke only entitled tools and download only permitted packages.
- Every `tools/call` uses central policy evaluation; `tools/list` filtering is not relied on for enforcement.
- Connector endpoints and credentials have their own approval/security lifecycle.
- Remote MCP uses a supported authentication model and validates audience/scope.
- Every administrative mutation and MCP operation produces a correlated, redacted audit record.
- Local installer verifies immutable package hash and safely installs without path traversal.
- Fresh GitHub clone works locally; CI tests Python, frontend, Postgres, MCP protocol, permissions, security and package installation.
- Two Azure App Service ZIPs can later be produced and deployed through Kudu ZIP Deploy API, with the exact same skill bundle and a verified rollback process.

---

## 18. One product decision to confirm

**For the future Azure deployment, should administrator and developer sign-in be Microsoft Entra ID only, or should the marketplace also keep its own username/password login as a fallback?**

Recommended default: Entra ID only for hosted users, with local username/password authentication retained strictly for local development and automated tests. This avoids maintaining a second hosted identity system and aligns with the intended governance model.

---

## 19. Current references

- Azure App Service ZIP deployment: https://learn.microsoft.com/en-us/azure/app-service/deploy-zip
- Azure App Service Linux Python configuration/build automation: https://learn.microsoft.com/en-us/azure/app-service/configure-language-python
- Azure App Service Python quickstart: https://learn.microsoft.com/en-us/azure/app-service/quickstart-python
- Azure App Service GitHub Actions deployment: https://learn.microsoft.com/en-us/azure/app-service/deploy-github-actions
- Model Context Protocol Authorization specification (2026-07-28): https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization
- Model Context Protocol Streamable HTTP transport specification: https://modelcontextprotocol.io/specification/2026-07-28/basic/transports
- GitHub Actions deployment environments: https://docs.github.com/en/actions/concepts/workflows-and-actions/deployment-environments
- GitHub environment plan restrictions: https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments

