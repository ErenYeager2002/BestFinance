import {
  render,
  screen,
  cleanup,
  fireEvent,
  within,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
const { hostFetch } = vi.hoisted(() => ({ hostFetch: vi.fn() }));
vi.mock("../../plugins/hostSdk/fetch", () => ({ hostFetch }));
import Page from "./index";

afterEach(() => {
  cleanup();
  hostFetch.mockReset();
  localStorage.clear();
  window.history.replaceState({}, "", "/ar-fast");
});

function workspace() {
  const batch = {
    id: "batch-ui",
    display_id: "BAT-ui",
    state: "running",
    progress: 35,
    business_items_pending: null as boolean | null,
    reconciliation_dates: ["2026-09-17", "2026-09-18", "2026-09-19"],
    result_metrics: {
      ledger_written: { state: "value", value: 2 },
      ledger_final_skipped: { state: "value", value: 0 },
      unallocated_pending: { state: "value", value: 0 },
      conflicts_pending: { state: "value", value: 0 },
      exceptions: { state: "value", value: 0 },
    },
    workflows: [
      {
        id: "wf-first",
        reconciliation_date: "2026-09-17",
        state: "succeeded",
        stage: "completed",
        progress: 100,
        artifacts: [],
      },
      {
        id: "wf-second",
        reconciliation_date: "2026-09-18",
        state: "running",
        stage: "applying",
        current_step: "ar_write_ledger",
        current_step_label: "写入盈亏并回读",
        progress: 60,
        artifacts: [],
        actions: [
          {
            id: "a",
            name: "ar_write_ledger",
            state: "running",
            error_message: "",
          },
        ],
      },
    ],
  };
  window.history.replaceState({}, "", "/ar-fast?batch=batch-ui");
  hostFetch.mockImplementation(async (path: string) => {
    if (path === "/ar-fast/connection")
      return Response.json({
        connected: true,
        data_migrated: true,
        user: { user_id: "alice", username: "Alice", role: "finance_user" },
      });
    if (path === "/ar-fast/configuration")
      return Response.json({ configured: true, can_run: true });
    if (path.startsWith("/ar-fast/materials"))
      return Response.json({ files: {}, material_set_id: null });
    if (path === "/ar-fast/material-state")
      return Response.json({ locked: true, reason: "任务进行中" });
    if (path === "/ar-fast/submissions") return Response.json([]);
    if (path.startsWith("/ar-fast/batches?")) return Response.json([batch]);
    if (path === "/ar-fast/batches/batch-ui") return Response.json(batch);
    if (path.includes("/result-details"))
      return Response.json({
        total: 1,
        next_offset: 1,
        dates: [],
        groups: [
          {
            id: "g",
            ar: "AR-ui",
            so: "SO-ui",
            date: "2026-09-18",
            categories: ["written"],
            records: [
              {
                record_id: "r",
                sod: "SOD-ui",
                reason: "写入并回读通过",
                final_state: "written",
              },
            ],
          },
        ],
      });
    throw new Error(path);
  });
  return batch;
}

describe("legacy workbench adapted to native finance", () => {
  it("keeps every planned date visible and shows pending date at zero with expanded steps", async () => {
    workspace();
    render(<Page />);
    const list = await screen.findByRole("list", { name: "批次日期任务列表" });
    const future = within(list).getByRole("button", {
      name: "查看 2026-09-19 进度",
    });
    expect(future).toHaveTextContent("0%");
    fireEvent.click(future);
    const progress = screen.getByRole("region", { name: "日期进度" });
    expect(
      within(progress).getByText("这一天尚未开始，等待前置日期完成。"),
    ).toBeInTheDocument();
    expect(within(progress).getByLabelText("任务进度 0%")).toBeInTheDocument();
    expect(
      within(progress).getByText("查看细分步骤").closest("details"),
    ).toHaveAttribute("open");
    expect(
      within(progress).queryByRole("button", { name: /查看.*取数/ }),
    ).toBeNull();
  });
  it("keeps result date controls in the summary and requests only the selected date without financial writes", async () => {
    const batch = workspace();
    batch.business_items_pending = false;
    render(<Page />);
    const results = await screen.findByRole("region", {
      name: "本批次核销结果",
    });
    expect(within(results).getByText("无待处理项")).toBeInTheDocument();
    fireEvent.mouseDown(
      within(results).getByRole("combobox", { name: "核销结果日期" }),
    );
    fireEvent.click(
      await screen.findByText("2026-09-18", {
        selector: ".ant-select-item-option-content",
      }),
    );
    fireEvent.click(
      within(results).getByRole("button", { name: "查看核销结果" }),
    );
    await screen.findByText("写入并回读通过");
    await waitFor(() =>
      expect(hostFetch).toHaveBeenCalledWith(
        expect.stringContaining("reconciliation_date=2026-09-18"),
        expect.anything(),
      ),
    );
    expect(
      hostFetch.mock.calls.every(
        ([, init]) => !init?.method || init.method === "GET",
      ),
    ).toBe(true);
    expect(
      within(results).getByRole("button", { name: "复制SO 号 SO-ui" }),
    ).toBeInTheDocument();
    fireEvent.click(
      within(results).getByRole("button", { name: "复制SO 号 SO-ui" }),
    );
    await screen.findByText("已选中编号，请按 Ctrl+C 或长按复制");
    expect(window.getSelection()?.toString()).toBe("SO-ui");
  });
  it("shows native pending when only the arrival flow needs manual handling", async () => {
    const batch = workspace();
    batch.business_items_pending = true;
    Object.assign(batch.result_metrics, {
      flow_manual_pending: { state: "value", value: 2 },
    });
    render(<Page />);
    const results = await screen.findByRole("region", { name: "本批次核销结果" });
    expect(within(results).getByText("有待处理项")).toBeInTheDocument();
    expect(within(results).queryByText("无待处理项")).toBeNull();
  });
  it("keeps the native unknown state while later dates have not been reviewed", async () => {
    workspace();
    render(<Page />);
    const results = await screen.findByRole("region", { name: "本批次核销结果" });
    expect(within(results).getByText("待处理项待核实")).toBeInTheDocument();
    expect(within(results).queryByText("无待处理项")).toBeNull();
  });

});
