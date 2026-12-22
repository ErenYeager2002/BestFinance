import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { App } from "antd";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import FinanceConfig from "./FinanceConfig";

const overview = {
  revision: 3,
  connections: [{ id: "zhiyun", title: "智云", filename: "zhiyun.local.json", fields: ["username", "password"], required: ["username", "password"], configured_fields: ["username", "password"], enabled: true, skills: ["receivable-writeoff-daily"] }],
  files: [{ skill: "receivable-writeoff-daily", display_name: "应收核销日清", path: "config/rules.json", size: 7, customized: false }],
  unresolved_files: [], runtimes: [{ id: "a", username: "测试用户", state: "running", pending: true }],
};
describe("FinanceConfig", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    fetchMock.mockReset();
    fetchMock.mockImplementation(async (_url, options) => ({ ok: true, json: async () => options?.method ? { revision: 4 } : overview }));
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());
  it("keeps stored secrets blank and sends only changed fields", async () => {
    render(<App><FinanceConfig /></App>);
    fireEvent.click(await screen.findByRole("button", { name: "配置连接" }));
    const dialog = await screen.findByRole("dialog");
    const inputs = within(dialog).getAllByPlaceholderText("留空保留已保存的值");
    expect(inputs[1]).toHaveValue("");
    fireEvent.change(inputs[0], { target: { value: "new-user" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "加密保存" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, init]) => init?.method === "PUT")).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT")!;
    expect(JSON.parse(init.body)).toEqual({ revision: 3, enabled: true, values: { username: "new-user" } });
  });
  it("shows pending activation and filters business files", async () => {
    render(<App><FinanceConfig /></App>);
    expect(await screen.findByText("测试用户 · 待应用")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "业务规则与模板" }));
    expect(await screen.findByText("config/rules.json")).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText("搜索规则或模板"), { target: { value: "missing" } });
    expect(await screen.findByText("没有匹配的规则或模板")).toBeInTheDocument();
  });
});
