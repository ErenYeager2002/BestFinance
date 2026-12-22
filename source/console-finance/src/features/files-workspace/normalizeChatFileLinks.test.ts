import { describe, expect, it } from "vitest";
import { deliveredPathAliases, extractDeliveredFileUrls, normalizeChatFileLinks } from "./normalizeChatFileLinks";

describe("finance voucher receipts", () => {
  const prefix = "file:///__bestfinance_delivered__/" + "c".repeat(64) + "/";
  const url = prefix + encodeURIComponent("金蝶凭证.xlsx");
  const receipt = (uri = url, state = "success", name = "run_finance_voucher") => ({
    type: "tool_call_output", content: [{ data: {
      name, state, call_id: "voucher",
      output: JSON.stringify([
        { type: "data", name: "金蝶凭证.xlsx", source: { type: "url", url: uri } },
        { type: "text", text: JSON.stringify({ files: [{ url: "file:///wrong.xlsx" }] }) },
      ]),
    } }],
  });
  it("uses only the verified data block, deduplicating repeated job receipts", () => {
    const urls = extractDeliveredFileUrls([receipt(), receipt()]);
    expect(urls).toEqual([url]);
    expect(normalizeChatFileLinks("[下载](金蝶凭证.xlsx)", urls)).toContain(encodeURIComponent(url));
  });
  it("ignores errors, unrelated tools, workspace paths and invalid delivery paths", () => {
    expect(extractDeliveredFileUrls([
      receipt(url, "error"), receipt(url, "success", "other"), receipt("file:///home/report.xlsx"),
      receipt(prefix + "extra%2Freport.xlsx"), receipt(prefix + "../report.xlsx"),
      receipt(prefix + "report.xlsx#L2"), receipt("file:///__bestfinance_delivered__/bad/report.xlsx"),
    ])).toEqual([]);
  });
  it("does not bind the voucher to a different file sent in the same message", () => {
    const path = "/work/results/normal.xlsx";
    const sent = prefix + "normal.xlsx";
    const aliases = deliveredPathAliases([
      { type: "tool_call", content: [{ data: {
        name: "send_file_to_user", call_id: "send", arguments: JSON.stringify({ file_path: path }),
      } }] },
      { type: "tool_call_output", content: [
        { data: { ...receipt(sent, "success", "send_file_to_user").content[0].data, call_id: "send" } },
        ...receipt().content,
      ] },
    ]);
    expect(aliases.get(path)).toBe(sent);
  });
});

describe("generated file link normalization", () => {
  it("converts only link destinations, including encoded Chinese paths", () => {
    expect(normalizeChatFileLinks("[a](file:///home/a.xlsx) [b](<file:///home/%E6%B5%8B%E8%AF%95.xlsx>)"))
      .toBe("[a](#qwenpaw-file=file%3A%2F%2F%2Fhome%2Fa.xlsx) [b](#qwenpaw-file=file%3A%2F%2F%2Fhome%2F%25E6%25B5%258B%25E8%25AF%2595.xlsx)");
  });
  it("preserves code, images, titles and external links", () => {
    const text = '```md\n[a](file:///home/a.xlsx)\n```\n`[a](file:///home/a.xlsx)`\n![a](file:///home/a.png)\n[a](https://example.com)';
    expect(normalizeChatFileLinks(text)).toBe(text);
    expect(normalizeChatFileLinks('[a](file:///home/a.xlsx "file:///title")')).toBe('[a](#qwenpaw-file=file%3A%2F%2F%2Fhome%2Fa.xlsx "file:///title")');
  });
  it("leaves unsafe destinations for the existing sanitizer", () => {
    for (const href of ["javascript:alert(1)", "file:///home/../secret.xlsx", "file://server/share.xlsx", "file:///home/%00a.xlsx"]) {
      const text = `[a](${href})`;
      expect(normalizeChatFileLinks(text)).toBe(text);
    }
  });
});

describe("relative links to files delivered in this response", () => {
  const uri = "file:///home/work/codex-test/结果/测试甲.xlsx";
  const result = (state = "success", url = uri) => ({type: "plugin_call_output", content: [{data: {
    name: "send_file_to_user", state,
    output: JSON.stringify([{type: "data", source: {type: "url", url}, name: "测试甲.xlsx"}]),
  }}]});
  it("uses a successful tool delivery rather than guessing a workspace path", () => {
    const urls = extractDeliveredFileUrls([result()]);
    expect(urls).toEqual([uri]);
    expect(normalizeChatFileLinks("[下载](结果/测试甲.xlsx)", urls)).toBe(
      `[下载](#qwenpaw-file=${encodeURIComponent(uri)})`,
    );
  });
  it("does not infer a destination from failed, ambiguous or unrelated output", () => {
    expect(extractDeliveredFileUrls([result("error")])).toEqual([]);
    expect(extractDeliveredFileUrls([result("success", "https://example.test/a.xlsx")])).toEqual([]);
    for (const href of ["结果/测试甲.xlsx", "../测试甲.xlsx", "https://example.test/测试甲.xlsx"]) {
      const text = `[下载](${href})`;
      expect(normalizeChatFileLinks(text, [uri, uri.replace("codex-test", "other")])).toBe(text);
    }
  });
});


it("binds original absolute file paths to the version actually returned by the same tool call", async () => {
  const { deliveredPathAliases, extractDeliveredFileUrls, normalizeChatFileLinks } = await import("./normalizeChatFileLinks");
  const src = "/work/output/report.xlsx";
  const url = "file:///__bestfinance_delivered__/" + "a".repeat(64) + "/report.xlsx";
  const messages = [
    {type: "plugin_call", content: [{data: {name: "send_file_to_user", call_id: "c", arguments: JSON.stringify({file_path: src})}}]},
    {type: "plugin_call_output", content: [{data: {name: "send_file_to_user", call_id: "c", state: "success", output: JSON.stringify([
      {type: "data", source: {type: "url", url}}
    ])}}]}
  ];
  const rendered = normalizeChatFileLinks("[结果](" + src + ")", extractDeliveredFileUrls(messages), deliveredPathAliases(messages));
  expect(rendered).toContain(encodeURIComponent(url));
});
