import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
const { download, error } = vi.hoisted(() => ({ download: vi.fn(), error: vi.fn() }));
vi.mock("../../api/modules/chat", () => ({ chatApi: {
  filePreviewUrl: (path: string) => `/api/files/preview/${path.replace(/^\/+/, "")}`,
} }));
vi.mock("../../api/authHeaders", () => ({ buildAuthHeaders: () => ({ Authorization: "Bearer test" }) }));
vi.mock("../../hooks/useAppMessage", () => ({ useAppMessage: () => ({ message: { error } }) }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../utils/downloadFileFromUrl", () => ({
  downloadFileFromUrl: download, DownloadCancelledError: class extends Error {},
}));
import Markdown from "@agentscope-ai/chat/lib/Markdown/Markdown";
vi.mock("@agentscope-ai/chat/lib/index", () => ({ useProviderContext: () => ({ getPrefixCls: (name: string) => name }) }));
import { ChatFileLink } from "./ChatFileLink";
import { normalizeChatFileLinks } from "./normalizeChatFileLinks";
describe("direct chat file download", () => {
  beforeEach(() => { download.mockReset().mockResolvedValue(undefined); error.mockReset(); });
  it("downloads with authentication without navigation or preview", async () => {
    const listener = vi.fn();
    window.addEventListener("qwenpaw:open-file-preview", listener);
    render(<ChatFileLink href="/home/demo/空白表格.csv">空白表格.csv</ChatFileLink>);
    const button = screen.getByRole("button", { name: "空白表格.csv" });
    expect(button).toHaveAttribute("type", "button");
    expect(button).not.toHaveAttribute("href");
    fireEvent.click(button);
    await waitFor(() => expect(download).toHaveBeenCalledOnce());
    expect(download).toHaveBeenCalledWith("/api/files/preview/home/demo/%E7%A9%BA%E7%99%BD%E8%A1%A8%E6%A0%BC.csv", "空白表格.csv", {
      headers: { Authorization: "Bearer test" }, errorMessage: "files.downloadFailed",
    });
    expect(listener).not.toHaveBeenCalled();
    window.removeEventListener("qwenpaw:open-file-preview", listener);
  });
  it("prevents duplicate requests while downloading", async () => {
    let finish!: () => void;
    download.mockImplementation(() => new Promise<void>((resolve) => { finish = resolve; }));
    render(<ChatFileLink href="/home/demo/a.xlsx">Excel</ChatFileLink>);
    const button = screen.getByRole("button", { name: "Excel" });
    fireEvent.click(button); fireEvent.click(button);
    expect(download).toHaveBeenCalledOnce();
    expect(button).toBeDisabled();
    finish(); await waitFor(() => expect(button).not.toBeDisabled());
  });
  it("reports download errors without opening a fallback page", async () => {
    download.mockRejectedValue(new Error("403"));
    render(<ChatFileLink href="/home/demo/a.xlsx">Excel</ChatFileLink>);
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    await waitFor(() => expect(error).toHaveBeenCalledWith("files.downloadFailed"));
  });
  it("keeps external links as ordinary links", () => {
    render(<ChatFileLink href="https://example.com/file.xlsx">External</ChatFileLink>);
    expect(screen.getByRole("link")).toHaveAttribute("href", "https://example.com/file.xlsx");
  });
});

it("keeps generated file URIs through the real Markdown renderer", async () => {
  download.mockReset().mockResolvedValue(undefined);
  render(<Markdown components={{ a: ChatFileLink }} content={normalizeChatFileLinks("[结果.xlsx](file:///home/demo/result.xlsx)")} />);
  fireEvent.click(await screen.findByRole("button", { name: "结果.xlsx" }));
  await waitFor(() => expect(download).toHaveBeenCalledWith(
    "/api/files/preview/home/demo/result.xlsx", "result.xlsx", expect.any(Object),
  ));
});

it.each([
  ["[结果.xlsx][r]\n\n[r]: file:///home/a.xlsx", "结果.xlsx", "a.xlsx"],
  ["<file:///home/a.xlsx>", "file:///home/a.xlsx", "a.xlsx"],
  ["[结果.xlsx](file:///a.xlsx)", "结果.xlsx", "a.xlsx"],
  ["[结果](file:///home/output)", "结果", "output"],
  ["[结果.xlsx](file&#58;///home/a.xlsx)", "结果.xlsx", "a.xlsx"],
  ["[结果.xlsx](file\\:///home/a.xlsx)", "结果.xlsx", "a.xlsx"],
])("downloads Markdown variant %s", async (content, label, filename) => {
  download.mockReset().mockResolvedValue(undefined);
  render(<Markdown components={{ a: ChatFileLink }} content={normalizeChatFileLinks(content)} />);
  fireEvent.click(await screen.findByRole("button", { name: label }));
  await waitFor(() => expect(download).toHaveBeenCalledWith(expect.stringContaining("/api/files/preview/"), filename, expect.any(Object)));
});

it.each(["a).xlsx", "a(1.xlsx"])("keeps the complete parenthesis filename %s", async (filename) => {
  download.mockReset().mockResolvedValue(undefined);
  render(<Markdown components={{ a: ChatFileLink }} content={normalizeChatFileLinks(`[下载](<file:///home/${filename}>)`)} />);
  fireEvent.click(await screen.findByRole("button", { name: "下载" }));
  await waitFor(() => expect(download).toHaveBeenCalledWith(`/api/files/preview/home/${encodeURIComponent(filename)}`, filename, expect.any(Object)));
});
