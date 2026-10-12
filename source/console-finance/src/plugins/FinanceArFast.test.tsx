import React from "react";
import * as antd from "antd";
import {
  render,
  screen,
  fireEvent,
  waitFor,
  cleanup,
  act,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let Page: React.ComponentType;
const hostFetch = vi.fn();
beforeEach(async () => {
  vi.resetModules();
  hostFetch.mockReset();
  Object.assign(window, {
    QwenPaw: {
      host: { React, antd, antdIcons: {}, fetch: hostFetch },
      route: {
        add: (_id: string, route: { component: React.ComponentType }) => {
          Page = route.component;
        },
      },
      menu: { add: vi.fn() },
    },
  });
  window.history.replaceState({}, "", "/ar-fast");
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("finance tool page", () => {
  it("continues polling after a temporary progress request failure", async () => {
    vi.useFakeTimers();
    let reads = 0;
    const batch = {
      id: "running",
      display_id: "BAT-running",
      state: "running",
      progress: 10,
      reconciliation_dates: [],
      workflows: [],
    };
    window.history.replaceState({}, "", "/ar-fast?batch=running");
    hostFetch.mockImplementation(async (path: string) => {
      if (path === "/ar-fast/connection")
        return Response.json({ connected: true, user: { user_id: "alice" } });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {}, material_set_id: null });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (path === "/ar-fast/submissions") return Response.json([]);
      if (path.startsWith("/ar-fast/batches?")) return Response.json([batch]);
      if (path === "/ar-fast/batches/running") {
        reads++;
        if (reads === 2) throw new Error("temporary connection failure");
        return Response.json({ ...batch, progress: reads >= 3 ? 40 : 10 });
      }
      throw new Error(path);
    });
    await import("../../../../../local-plugins/finance-ar-fast/ui.tsx");
    render(<Page />);
    await act(async () => {
      await Promise.resolve();
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(reads).toBe(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(reads).toBe(3);
    expect(screen.getByText("40%")).toBeInTheDocument();
  });
  it("ignores a late response after the user selects another batch", async () => {
    let resolveOld: (value: Response) => void = () => {};
    let reads = 0;
    const oldBatch = {
      id: "old",
      display_id: "BAT-A",
      state: "succeeded",
      progress: 100,
      reconciliation_dates: [],
      workflows: [],
    };
    const newBatch = { ...oldBatch, id: "new", display_id: "BAT-B" };
    window.history.replaceState({}, "", "/ar-fast?batch=old");
    hostFetch.mockImplementation(async (path: string) => {
      if (path === "/ar-fast/connection")
        return Response.json({ connected: true, user: { user_id: "alice" } });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {}, material_set_id: null });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (path === "/ar-fast/submissions") return Response.json([]);
      if (path.startsWith("/ar-fast/batches?"))
        return Response.json([oldBatch, newBatch]);
      if (path === "/ar-fast/batches/old") {
        reads++;
        return reads === 1
          ? Response.json(oldBatch)
          : new Promise<Response>((resolve) => {
              resolveOld = resolve;
            });
      }
      if (path === "/ar-fast/batches/new") return Response.json(newBatch);
      throw new Error(path);
    });
    await import("../../../../../local-plugins/finance-ar-fast/ui.tsx");
    render(<Page />);
    fireEvent.click(await screen.findByRole("button", { name: "刷新进度" }));
    fireEvent.mouseDown(screen.getByRole("combobox", { name: "选择任务" }));
    fireEvent.click(await screen.findByText("BAT-B · 已完成 ·"));
    await screen.findByText("BAT-B", { selector: ".ant-card-head-title" });
    await act(async () => {
      resolveOld(Response.json(oldBatch));
    });
    expect(
      screen.getByText("BAT-B", { selector: ".ant-card-head-title" }),
    ).toBeInTheDocument();
  });

  it("shows the remote conflict reason and downloads through authenticated host fetch", async () => {
    const blobUrl = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:finance-result");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const batch = {
      id: "batch-1",
      display_id: "BAT-1",
      state: "succeeded",
      progress: 100,
      fetched_data_available: true,
      reconciliation_dates: ["2026-09-17"],
      workflows: [
        {
          id: "wf-1",
          reconciliation_date: "2026-09-17",
          state: "succeeded",
          artifacts: [{ file_id: "result", name: "核销日清.xlsx" }],
        },
      ],
    };
    window.history.replaceState({}, "", "/ar-fast?batch=batch-1");
    hostFetch.mockImplementation(async (path: string) => {
      if (path === "/ar-fast/connection")
        return Response.json({ connected: true, user: { user_id: "alice" } });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {}, material_set_id: null });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (path === "/ar-fast/submissions") return Response.json([]);
      if (path.includes("/fetched-data"))
        return Response.json({ datasets: [], ar_groups: [], total: 0 });
      if (path.startsWith("/ar-fast/batches?")) return Response.json([batch]);
      if (path === "/ar-fast/batches/batch-1") return Response.json(batch);
      if (path.includes("/result-details"))
        return Response.json({
          total: 1,
          next_offset: 1,
          dates: [],
          groups: [
            {
              id: "g1",
              ar: "AR-test",
              so: "SO-test",
              date: "2026-09-17",
              categories: ["conflict"],
              records: [
                {
                  record_id: "r1",
                  sod: "SOD-test",
                  reason: "当前表已有不同核销金额，需核对",
                  final_state: "conflict",
                },
              ],
            },
          ],
        });
      if (path.endsWith("/download"))
        return new Response(new Blob(["workbook"]));
      throw new Error(path);
    });
    await import("../../../../../local-plugins/finance-ar-fast/ui.tsx");
    render(<Page />);
    fireEvent.click(
      await screen.findByRole("button", { name: "查看核销结果" }),
    );
    await screen.findByText("当前表已有不同核销金额，需核对");
    fireEvent.click(screen.getByRole("button", { name: "下载 核销日清.xlsx" }));
    await waitFor(() => expect(blobUrl).toHaveBeenCalled());
    expect(hostFetch).toHaveBeenCalledWith(
      "/ar-fast/batches/batch-1/files/result/download",
    );
    fireEvent.click(screen.getByRole("button", { name: "查看取数数据" }));
    fireEvent.mouseDown(
      await screen.findByRole("combobox", { name: "数据集" }),
    );
    fireEvent.click(await screen.findByText("核销明细"));
    await waitFor(() =>
      expect(hostFetch).toHaveBeenCalledWith(
        expect.stringContaining("dataset=writeoffs"),
        expect.anything(),
      ),
    );
  });

  it("resolves an uncertain submission by associating the selected batch without starting again", async () => {
    const batch = {
      id: "created",
      display_id: "BAT-created",
      state: "succeeded",
      progress: 100,
      reconciliation_dates: ["2026-09-17"],
      workflows: [],
    };
    let unresolved = true;
    window.history.replaceState({}, "", "/ar-fast?batch=created");
    hostFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/ar-fast/connection")
        return Response.json({ connected: true, user: { user_id: "alice" } });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {}, material_set_id: null });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (path.startsWith("/ar-fast/batches?")) return Response.json([batch]);
      if (path === "/ar-fast/batches/created") return Response.json(batch);
      if (path === "/ar-fast/submissions")
        return Response.json(
          unresolved ? [{ request_id: "intent", dates: ["2026-09-17"] }] : [],
        );
      if (
        path === "/ar-fast/submissions/intent/resolve" &&
        init?.method === "POST"
      ) {
        expect(JSON.parse(String(init.body))).toEqual({ batch_id: "created" });
        unresolved = false;
        return Response.json(batch);
      }
      throw new Error(path);
    });
    await import("../../../../../local-plugins/finance-ar-fast/ui.tsx");
    render(<Page />);
    const associate = await screen.findByRole("button", {
      name: "核实并关联当前批次",
    });
    await waitFor(() => expect(associate).toBeEnabled());
    fireEvent.click(associate);
    fireEvent.click(
      await screen.findByRole("button", { name: /^(OK|确\s*定)$/ }),
    );
    await waitFor(() =>
      expect(screen.queryByText("启动结果待核实：2026-09-17")).toBeNull(),
    );
    expect(
      hostFetch.mock.calls.some(
        ([path, init]) =>
          path === "/ar-fast/batches" && init?.method === "POST",
      ),
    ).toBe(false);
  });

  it("binds through a form, groups yearly materials, and submits only selected files", async () => {
    const submissions: unknown[] = [];
    hostFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/ar-fast/connection")
        return Response.json(
          init?.method === "POST"
            ? { connected: true, user: { user_id: "alice", username: "alice" } }
            : { connected: false },
        );
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({
          material_set_id: "v17",
          material_version: 17,
          files: {
            profit_loss_ledgers: [
              {
                file_id: "old",
                name: "2026-old.xlsx",
                year: 2026,
                selected: true,
              },
              {
                file_id: "new",
                name: "2026-new.xlsx",
                year: 2026,
                selected: false,
              },
              {
                file_id: "prior",
                name: "2025.xlsx",
                year: 2025,
                selected: true,
              },
            ],
            receipt_flow_table: [
              { file_id: "flow", name: "flow.xlsx", selected: true },
            ],
          },
        });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (
        path.startsWith("/ar-fast/batches?") ||
        path === "/ar-fast/submissions"
      )
        return Response.json([]);
      if (path === "/ar-fast/batches" && init?.method === "POST") {
        submissions.push(JSON.parse(String(init.body)));
        return Response.json({
          id: "batch-1",
          display_id: "BAT-1",
          state: "running",
          progress: 5,
          workflows: [],
          reconciliation_dates: [],
        });
      }
      throw new Error(path);
    });
    await import("../../../../../local-plugins/finance-ar-fast/ui.tsx");
    render(<Page />);
    fireEvent.change(await screen.findByLabelText("财务平台账号"), {
      target: { value: "alice" },
    });
    fireEvent.change(screen.getByLabelText("财务平台密码"), {
      target: { value: "secret" },
    });
    fireEvent.click(screen.getByRole("button", { name: "绑定财务账号" }));
    await screen.findByText("2026-new.xlsx");
    fireEvent.click(screen.getByRole("checkbox", { name: "2026-new.xlsx" }));
    expect(
      screen.getByRole("checkbox", { name: "2026-old.xlsx" }),
    ).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "2025.xlsx" })).toBeChecked();
    fireEvent.change(screen.getByLabelText("开始日期"), {
      target: { value: "2026-09-17" },
    });
    fireEvent.change(screen.getByLabelText("结束日期"), {
      target: { value: "2026-09-18" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始核销" }));
    await waitFor(() => expect(submissions).toHaveLength(1));
    expect(submissions[0]).toMatchObject({
      expected_material_set_id: "v17",
      reconciliation_dates: ["2026-09-17", "2026-09-18"],
      files: {
        profit_loss_ledgers: ["new", "prior"],
        receipt_flow_table: ["flow"],
      },
    });
    expect(screen.queryByLabelText("财务平台密码")).toBeNull();
  });
});
