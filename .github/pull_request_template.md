## Summary

Describe the change and why it is needed.

## Governance & Security Checklist

- [ ] No secrets, tokens, `.env`, or private `agent-skills` bundle files are committed.
- [ ] Every new/changed endpoint or MCP tool enforces central PDP policy (`default deny`).
- [ ] All admin mutations and MCP invocations emit correlated, secret-redacted audit events.
- [ ] Alembic migration added/updated if database schema changed.
- [ ] `ruff check`, `mypy`, `pytest`, and `npm --prefix frontend run build` pass locally.
