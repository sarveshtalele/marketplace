import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { App } from "../app/App";

describe("Governed Marketplace Portal", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders first-run bootstrap screen when setup_complete is false", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ setup_complete: false, auth_mode: "local", env: "local" }),
      })
    );

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText(/First-Run Platform Owner Setup/i)).toBeInTheDocument();
    });
  });

  it("hides admin governance links for developer role", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/setup/status") {
        return Promise.resolve({
          ok: true,
          json: async () => ({ setup_complete: true, auth_mode: "local", env: "local" }),
        });
      }
      if (url === "/api/v1/me") {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            env: "local",
            user: {
              id: "u1",
              username: "dev1",
              email: "dev1@example.org",
              display_name: "Developer One",
              roles: ["developer"],
              group_ids: [],
              tenant_id: "default",
              status: "active",
            },
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({
          env: "local",
          viewer: "dev1",
          kpis: {
            total_artifacts: 2,
            published_skills: 1,
            published_tools: 1,
            active_users: 2,
            pending_approvals: 0,
            pending_access_requests: 0,
            total_executions: 0,
            denied_executions: 0,
            failed_scans: 0,
          },
        }),
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText(/Developer One/i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/Users & Groups/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Access Matrix & Simulator/i)).not.toBeInTheDocument();
  });
});
