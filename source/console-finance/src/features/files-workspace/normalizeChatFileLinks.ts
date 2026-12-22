import { fromMarkdown } from "mdast-util-from-markdown";
import type { Definition, Nodes } from "mdast";
import { parseChatFileLink, parseInternalFileLink } from "./internalFileLinks";

export const CHAT_FILE_FRAGMENT = "#qwenpaw-file=";

/** Carry validated file URIs through Markdown sanitization to ChatFileLink.
 * This is a local rendering marker, not a URL or an authorization token.
 */
export function normalizeChatFileLinks(content: string, deliveredUrls: readonly string[] = [], aliases?: ReadonlyMap<string, string>): string {
  const tree = fromMarkdown(content);
  const definitions = new Map<string, Definition>();
  const collect = (node: Nodes) => {
    if (node.type === "definition" && !definitions.has(node.identifier)) {
      definitions.set(node.identifier, node);
    }
    if ("children" in node) node.children.forEach(collect);
  };
  collect(tree);
  const edits: { start: number; end: number; text: string }[] = [];
  const visit = (node: Nodes) => {
    if (node.type === "link" || node.type === "linkReference") {
      const destination = node.type === "link" ? node : definitions.get(node.identifier);
      const url = resolveDeliveredFileUrl(destination?.url ?? "", deliveredUrls, aliases);
      const start = node.position?.start.offset;
      const end = node.position?.end.offset;
      if (url?.startsWith("file:///") && start !== undefined && end !== undefined &&
          parseChatFileLink(url, (path) => path)?.artifactUrl) {
        const raw = content.slice(start, end);
        const lastChild = node.children[node.children.length - 1];
        const childEnd = lastChild?.position?.end.offset ?? start + 1;
        const labelEnd = content.indexOf("]", childEnd);
        // Inline and reference links retain the original label Markdown.
        const label = raw.startsWith("[") && labelEnd >= 0 && labelEnd < end
          ? content.slice(start + 1, labelEnd)
          : url.replace(/([\\`*_[\]<>])/g, "\\$1");
        const title = destination?.title
          ? ` "${destination.title.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`
          : "";
        edits.push({ start, end, text: `[${label}](${CHAT_FILE_FRAGMENT}${encodeURIComponent(url).replace(/\(/g, "%28").replace(/\)/g, "%29")}${title})` });
        return;
      }
    }
    if ("children" in node) node.children.forEach(visit);
  };
  visit(tree);
  let result = content;
  for (const edit of edits.sort((a, b) => b.start - a.start)) {
    result = result.slice(0, edit.start) + edit.text + result.slice(edit.end);
  }
  return result;
}


function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" ? value as Record<string, unknown> : null;
}

/** Only successful delivery tools in this response supply path evidence. */
export function extractDeliveredFileUrls(messages: unknown): string[] {
  if (!Array.isArray(messages)) return [];
  const urls = new Set<string>();
  for (const message of messages) {
    const item = record(message);
    if (!item || !["plugin_call_output", "tool_call_output"].includes(String(item.type))) continue;
    const contents = Array.isArray(item.content) ? item.content : [];
    const callName = contents.map(content => record(record(content)?.data)?.name).find(Boolean);
    for (const content of contents) {
      const data = record(record(content)?.data);
      const name = data?.name ?? callName;
      if ((name !== "send_file_to_user" && name !== "run_finance_voucher") ||
          data?.state !== "success" || typeof data.output !== "string") continue;
      let blocks: unknown;
      try { blocks = JSON.parse(data.output); } catch { continue; }
      if (!Array.isArray(blocks)) continue;
      for (const block of blocks) {
        const entry = record(block);
        const source = record(entry?.source);
        const url = source?.url;
        if (entry?.type !== "data" || source?.type !== "url" ||
            typeof url !== "string" || !url.startsWith("file:///")) continue;
        const target = parseChatFileLink(url, path => path);
        if (!target?.artifactUrl) continue;
        // The Hub gives vouchers immutable delivery paths, never workspace paths.
        if (name === "run_finance_voucher" &&
            (url.includes("#") || !/^\/__bestfinance_delivered__\/[a-f0-9]{64}\/[^/]+$/.test(target.path))) continue;
        urls.add(url);
      }
    }
  }
  return [...urls];
}

export function deliveredPathAliases(messages: unknown): Map<string, string> {
  const byCall = new Map<string, string>();
  const aliases = new Map<string, string>();
  if (!Array.isArray(messages)) return aliases;
  for (const message of messages) {
    const item = record(message);
    if (!item || !Array.isArray(item.content)) continue;
    for (const part of item.content) {
      const data = record(record(part)?.data);
      if (!data || typeof data.call_id !== "string") continue;
      if (data.name === "send_file_to_user" && typeof data.arguments === "string") {
        try {
          const args = record(JSON.parse(data.arguments));
          if (typeof args?.file_path === "string") {
            const path = parseChatFileLink(args.file_path, value => value)?.path;
            if (path) byCall.set(data.call_id, path);
          }
        } catch { /* incomplete streaming arguments */ }
      }
      const path = byCall.get(data.call_id);
      if (!path || data.state !== "success" || (data.name && data.name !== "send_file_to_user")) continue;
      // A voucher in the same message must not become an alias for a send_file input.
      const output = { type: item.type, content: [{ data: { ...data, name: "send_file_to_user" } }] };
      for (const url of extractDeliveredFileUrls([output])) {
        if (url.startsWith("file:///__bestfinance_delivered__/")) {
          const previous = aliases.get(path);
          aliases.set(path, previous === undefined || previous === url ? url : "");
        }
      }
    }
  }
  return aliases;
}

function resolveDeliveredFileUrl(href: string, urls: readonly string[], aliases?: ReadonlyMap<string, string>): string {
  const target = parseChatFileLink(href, path => path);
  if (target && !target.line && !target.column) {
    const exact = aliases?.get(target.path);
    if (exact) return exact;
  }
  const relative = parseInternalFileLink(href);
  if (!relative || relative.line || relative.column) return href;
  const matches = new Map<string, string>();
  for (const url of urls) {
    if (!url.startsWith("file:///")) continue;
    const target = parseChatFileLink(url, path => path);
    if (target?.artifactUrl && target.path.endsWith("/" + relative.path)) matches.set(target.path, url);
  }
  return matches.size === 1 ? [...matches.values()][0] : href;
}
