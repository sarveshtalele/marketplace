import React from "react";

const OK_STATES = new Set(["published", "allowed", "allow", "passed", "active", "approved", "validated", "true"]);
const WARN_STATES = new Set(["pending_approval", "pending", "quarantined", "validating", "security_review", "deprecated", "medium"]);
const DANGER_STATES = new Set(["revoked", "denied", "deny", "failed", "rejected", "suspended", "disabled", "high", "critical", "false"]);

export function StatusBadge({ value }: { value: string | boolean | null | undefined }) {
  const str = String(value ?? "unknown");
  const lower = str.toLowerCase();
  let cls = "badge badge-neutral";
  if (OK_STATES.has(lower)) cls = "badge badge-ok";
  else if (WARN_STATES.has(lower)) cls = "badge badge-warn";
  else if (DANGER_STATES.has(lower)) cls = "badge badge-danger";
  return <span className={cls}>{str}</span>;
}
