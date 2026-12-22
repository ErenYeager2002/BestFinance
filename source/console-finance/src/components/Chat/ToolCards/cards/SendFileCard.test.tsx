// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
const { download } = vi.hoisted(() => ({ download: vi.fn().mockResolvedValue(undefined) }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../../../../api/authHeaders", () => ({ buildAuthHeaders: () => ({ Authorization: "Bearer fixture" }) }));
vi.mock("../../../../api/modules/chat", () => ({ chatApi: { filePreviewUrl: (path: string) => `/api/files/preview/${path.replace(/^\/+/, "")}` } }));
vi.mock("../../../../hooks/useAppMessage", () => ({ useAppMessage: () => ({ message: { error: vi.fn() } }) }));
vi.mock("../../../../utils/downloadFileFromUrl", () => ({ downloadFileFromUrl: download, DownloadCancelledError: class extends Error {} }));
vi.mock("../shared", () => ({
  ToolCardShell: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
  MediaPreview: () => <div>legacy preview</div>,
}));
vi.mock("../shared/utils", () => ({
  shortFileName: () => "codex测试.csv",
  getMediaInfo: () => ({ url: "/api/files/preview/home/demo/codex测试.csv", name: "codex测试.csv", type: "file" }),
}));
import SendFileCard from "./SendFileCard";
describe("SendFileCard", () => {
  it("downloads the actual tool artifact with authentication without opening preview", async () => {
    const listener = vi.fn();
    window.addEventListener("qwenpaw:open-file-preview", listener);
    render(<SendFileCard content={{type: "tool_call", id: "send-1", name: "send_file_to_user", status: "done", params: {file_path: "/home/demo/codex测试.csv"}}} />);
    fireEvent.click(screen.getByRole("button", { name: "codex测试.csv" }));
    await waitFor(() => expect(download).toHaveBeenCalledOnce());
    expect(download).toHaveBeenCalledWith("/api/files/preview/home/demo/codex%E6%B5%8B%E8%AF%95.csv", "codex测试.csv", {headers: {Authorization: "Bearer fixture"}, errorMessage: "files.downloadFailed"});
    expect(listener).not.toHaveBeenCalled();
    expect(screen.queryByText("legacy preview")).not.toBeInTheDocument();
    window.removeEventListener("qwenpaw:open-file-preview", listener);
  });
});
