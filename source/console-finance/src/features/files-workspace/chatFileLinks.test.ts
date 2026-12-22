import { describe, expect, it } from "vitest";
import { parseChatFileLink } from "./internalFileLinks";

const preview = (path: string) => `/api/files/preview/${path.replace(/^\/+/, "")}`;

describe("chat generated file links", () => {
  it("routes the generated CSV absolute link through the file API", () => {
    const path = "/home/demo/workspaces/default/绌虹櫧琛ㄦ牸.csv";
    expect(parseChatFileLink(path, preview)).toEqual({
      source: "attachment", path,
      artifactUrl: preview(encodeURI(path)),
    });
  });

  it("normalizes a local file URI and encoded Chinese filename", () => {
    const path = "/home/demo/workspaces/default/绌虹櫧琛ㄦ牸.csv";
    expect(parseChatFileLink(`file://${encodeURI(path)}`, preview)).toEqual(
      parseChatFileLink(path, preview),
    );
  });

  it("keeps spaces and encoded delimiters inside the file URL", () => {
    const target = parseChatFileLink("/home/demo/report%20%231.csv", preview);
    expect(target?.path).toBe("/home/demo/report #1.csv");
    expect(target?.artifactUrl).toBe("/api/files/preview/home/demo/report%20%231.csv");
  });

  it("retains relative file references and line numbers", () => {
    expect(parseChatFileLink("src/app.py#L12", preview)).toEqual({
      source: "workspace", path: "src/app.py", line: 12, column: undefined,
    });
  });

  it.each([
    "https://example.com/report.csv", "//example.com/report.csv",
    "file://other-host/report.csv", "/settings", "/api/models",
    "/home/demo/../secret.csv", "/home/demo/%2e%2e/secret.csv",
    "javascript:alert(1)", "/home/demo/bad%00.csv",
  ])("does not reinterpret web URLs or unsafe paths: %s", (href) => {
    expect(parseChatFileLink(href, preview)).toBeNull();
  });
});
