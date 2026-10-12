import {
  render,
  screen,
  cleanup,
  waitFor,
  fireEvent,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const { hostFetch } = vi.hoisted(() => ({ hostFetch: vi.fn() }));
vi.mock("../../plugins/hostSdk/fetch", () => ({ hostFetch }));
const randomUUIDDescriptor = Object.getOwnPropertyDescriptor(
  crypto,
  "randomUUID",
);

afterEach(() => {
  if (randomUUIDDescriptor)
    Object.defineProperty(crypto, "randomUUID", randomUUIDDescriptor);
  else Reflect.deleteProperty(crypto, "randomUUID");
  cleanup();
  hostFetch.mockReset();
  localStorage.clear();
  window.history.replaceState({}, "", "/ar-fast");
});

describe("native receivables workspace", () => {
  it.each(["native", "http"])(
    "reuses the persisted request id after a lost response in %s browsers",
    async (environment) => {
      if (environment === "http")
        Object.defineProperty(crypto, "randomUUID", {
          value: undefined,
          configurable: true,
        });
      const requests: { request_id: string }[] = [];
      hostFetch.mockImplementation(async (path: string, init?: RequestInit) => {
        if (path === "/ar-fast/connection")
          return Response.json({
            connected: true,
            data_migrated: false,
            user: { user_id: "alice", username: "Alice", role: "finance_user" },
          });
        if (path === "/ar-fast/configuration")
          return Response.json({ configured: true, can_run: true });
        if (path.startsWith("/ar-fast/materials"))
          return Response.json({
            files: {
              profit_loss_ledgers: [
                { file_id: "ledger", name: "2026年盈亏.xlsx", selected: true },
              ],
              receipt_flow_table: [
                { file_id: "flow", name: "2026年流转.xlsx", selected: true },
              ],
            },
            material_set_id: "v1",
          });
        if (path === "/ar-fast/material-state")
          return Response.json({ locked: false });
        if (
          path.startsWith("/ar-fast/batches?") ||
          path === "/ar-fast/submissions"
        )
          return Response.json([]);
        if (path.startsWith("/ar-fast/submissions/"))
          return Response.json({ detail: "not received" }, { status: 404 });
        if (path === "/ar-fast/batches" && init?.method === "POST") {
          requests.push(JSON.parse(String(init.body)));
          if (requests.length === 1) throw new Error("连接中断");
          return Response.json({
            id: "batch",
            display_id: "BAT-TEST",
            state: "succeeded",
            reconciliation_dates: [],
            workflows: [],
            progress: 100,
          });
        }
        throw new Error(path);
      });
      const { default: Page } = await import("./index");
      render(<Page />);
      fireEvent.click(await screen.findByRole("button", { name: "开始核销" }));
      await screen.findByText("连接中断");
      await waitFor(() =>
        expect(screen.getByRole("button", { name: /开始核销/ })).toBeEnabled(),
      );
      fireEvent.click(screen.getByRole("button", { name: /开始核销/ }));
      await waitFor(() => expect(requests).toHaveLength(2));
      expect(requests[0].request_id).toMatch(
        /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
      );
      expect(requests[0].request_id).toBe(requests[1].request_id);
      await screen.findByText("BAT-TEST", { selector: ".ant-card-head-title" });
      expect(localStorage.getItem("bestfinance.ar.pending.alice")).toBeNull();
    },
  );
  it("lets administrators configure an explicitly selected user's business login", async () => {
    hostFetch.mockImplementation(async (path: string) => {
      if (path === "/ar-fast/connection")
        return Response.json({
          connected: true,
          data_migrated: false,
          user: { user_id: "admin", username: "Admin", role: "skill_admin" },
        });
      if (path === "/ar-fast/administration/users")
        return Response.json([
          { user_id: "admin", username: "Admin", configured: false },
          { user_id: "alice", username: "Alice", configured: false },
        ]);
      if (path === "/ar-fast/configuration")
        return Response.json({ configured: false });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {} });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (
        path === "/ar-fast/submissions" ||
        path.startsWith("/ar-fast/batches?")
      )
        return Response.json([]);
      throw new Error(path);
    });
    const { default: Page } = await import("./index");
    render(<Page />);
    expect(
      await screen.findByRole("button", { name: "保存智云配置" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("combobox", { name: "配置用户" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("智云账号")).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "开始核销" }),
    ).toBeDisabled();
  });
  it("uses the signed in BestFinance account without a legacy binding form", async () => {
    hostFetch.mockImplementation(async (path: string) => {
      if (path === "/ar-fast/connection")
        return Response.json({
          connected: true,
          mode: "native",
          data_migrated: false,
          user: { user_id: "alice", username: "Alice", role: "finance_user" },
        });
      if (path.startsWith("/ar-fast/materials"))
        return Response.json({ files: {}, material_set_id: null });
      if (path === "/ar-fast/material-state")
        return Response.json({ locked: false });
      if (path === "/ar-fast/configuration")
        return Response.json({ configured: false });
      if (
        path === "/ar-fast/submissions" ||
        path.startsWith("/ar-fast/batches?")
      )
        return Response.json([]);
      throw new Error(path);
    });
    const { default: Page } = await import("./index");
    render(<Page />);
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(
      screen.queryByText("绑定自己的财务平台账号"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "解绑" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "保存智云配置" }),
    ).not.toBeInTheDocument();
    await waitFor(() =>
      expect(hostFetch).toHaveBeenCalledWith(
        expect.stringContaining("/ar-fast/materials"),
        undefined,
      ),
    );
    expect(
      screen.getByText(/本账号的核销材料与任务记录独立管理/),
    ).toBeInTheDocument();
  });
});
