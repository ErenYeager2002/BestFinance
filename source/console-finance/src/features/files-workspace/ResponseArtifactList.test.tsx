// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import AgentScopeRuntimeResponseBuilder from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/Response/Builder.js";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) =>
      ({
        "files.artifactCreated": "已新增",
        "files.artifactModified": "已修改",
        "files.artifactsCollapse": "收起",
        "files.artifactsExpand": "展开更多",
      })[key] ?? key,
  }),
}));

import ResponseArtifactList from "./ResponseArtifactList";

function successfulFileIo(path: string, name = "write_file") {
  return [
    {
      id: `result-${path}`,
      type: "tool_call_output",
      status: "completed",
      content: [
        {
          data: {
            call_id: `call-${path}`,
            name,
            arguments: JSON.stringify({ file_path: path }),
          },
        },
        { data: { call_id: `call-${path}`, state: "success" } },
      ],
    },
  ];
}

describe("ResponseArtifactList", () => {
  it("renders each file as a flat preview entry", () => {
    render(
      <ResponseArtifactList
        messages={[
          ...successfulFileIo("snack-shop/public/main.js"),
          ...successfulFileIo("snack-shop/package.json"),
        ]}
      />,
    );

    expect(screen.getByText("main.js")).toBeInTheDocument();
    expect(screen.getByText("snack-shop/public/main.js")).toBeInTheDocument();
    expect(screen.getByText("package.json")).toBeInTheDocument();
    expect(screen.getAllByText("已新增")).toHaveLength(2);
    expect(screen.getAllByText("已新增")[0].tagName).toBe("SMALL");
  });

  it("marks edit and append operations as modified", () => {
    render(
      <ResponseArtifactList
        messages={[
          ...successfulFileIo("notes.md", "edit_file"),
          ...successfulFileIo("journal.md", "append_file"),
        ]}
      />,
    );

    expect(screen.getAllByText("已修改")).toHaveLength(2);
  });

  it("collapses files beyond two rows and allows expanding them", () => {
    render(
      <ResponseArtifactList
        messages={Array.from({ length: 3 }, (_, index) =>
          successfulFileIo(`file-${index}.md`),
        ).flat()}
      />,
    );

    const toggle = screen.getByRole("button", { name: /展开更多/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("收起")).toBeInTheDocument();
  });

  it("shows two columns when the response has enough width", () => {
    const rect = vi
      .spyOn(HTMLElement.prototype, "getBoundingClientRect")
      .mockReturnValue({ width: 700 } as DOMRect);
    render(
      <ResponseArtifactList
        messages={Array.from({ length: 5 }, (_, index) =>
          successfulFileIo(`wide-${index}.md`),
        ).flat()}
      />,
    );

    expect(
      screen.queryByRole("button", { name: "wide-0.md wide-0.md" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /展开更多/ }),
    ).toBeInTheDocument();
    rect.mockRestore();
  });

  it("opens the existing file preview when clicked", () => {
    const listener = vi.fn();
    window.addEventListener("qwenpaw:open-file-preview", listener);
    render(
      <ResponseArtifactList messages={successfulFileIo("reports/final.md")} />,
    );

    fireEvent.click(
      screen.getByRole("button", {
        name: "final.md reports/final.md",
      }),
    );

    const event = listener.mock.calls[0][0] as CustomEvent;
    expect(event.detail.target).toEqual({
      source: "workspace",
      path: "reports/final.md",
      root: "project",
    });
    window.removeEventListener("qwenpaw:open-file-preview", listener);
  });

  it("renders nothing when the response has no successful file IO", () => {
    const { container } = render(
      <ResponseArtifactList
        messages={[
          { type: "message", content: [{ text: "hello" }] },
          {
            type: "tool_call_output",
            content: [
              {
                data: {
                  name: "shell",
                  arguments: JSON.stringify({
                    file_path: "not-an-artifact.md",
                  }),
                },
              },
              { data: { state: "success" } },
            ],
          },
        ]}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it("renders a live SSE file after ResponseCard merges its tool result", () => {
    const liveOutput = [
      {
        id: "write-call",
        type: "tool_call",
        content: [
          {
            data: {
              call_id: "write-call",
              name: "write_file",
              arguments: JSON.stringify({ file_path: "result.md" }),
            },
          },
        ],
      },
      {
        id: "write-output",
        type: "tool_call_output",
        content: [{ data: { call_id: "write-call", state: "success" } }],
      },
    ];
    const messages = AgentScopeRuntimeResponseBuilder.mergeToolMessages(
      liveOutput as never,
    );

    render(<ResponseArtifactList messages={messages} />);

    expect(
      screen.getByRole("button", { name: "result.md result.md" }),
    ).toBeInTheDocument();
  });

  it("does not show failed file operations", () => {
    const { container } = render(
      <ResponseArtifactList
        messages={[
          {
            type: "tool_call_output",
            status: "failed",
            content: [
              {
                data: {
                  call_id: "failed-write",
                  name: "write_file",
                  arguments: JSON.stringify({ file_path: "failed.md" }),
                },
              },
              { data: { call_id: "failed-write", state: "failed" } },
            ],
          },
        ]}
      />,
    );

    expect(container).toBeEmptyDOMElement();
  });
});

vi.mock("./ChatFileLink", () => ({ ChatFileLink: ({ children }: { children: React.ReactNode }) => <button>{children}</button> }));

function deliveredFile(state = "success") {
  return { type: "tool_call_output", content: [{ data: {
    name: "send_file_to_user", state,
    output: JSON.stringify([{ type: "data", name: "交付结果.xlsx", source: { type: "url", url: "file:///home/work/交付结果.xlsx" } }]),
  } }] };
}
it("shows delivered files outside steps even without a final Markdown link, deduplicated", () => {
  render(<ResponseArtifactList messages={[deliveredFile(), deliveredFile()]} />);
  expect(screen.getAllByText("交付结果.xlsx")).toHaveLength(1);
});
it("does not promote a failed delivery into results", () => {
  const { container } = render(<ResponseArtifactList messages={[deliveredFile("error")]} />);
  expect(container).toBeEmptyDOMElement();
});

it("shows delivered attachments after live call/result merging", () => {
  const result = deliveredFile();
  const output = result.content[0].data;
  const messages = AgentScopeRuntimeResponseBuilder.mergeToolMessages([
    { id: "send", type: "tool_call", content: [{ data: { name: output.name, call_id: "send", arguments: "{}" } }] },
    { id: "sent", type: "tool_call_output", content: [{ data: { call_id: "send", state: output.state, output: output.output } }] },
  ] as never);
  render(<ResponseArtifactList messages={messages} />);
  expect(screen.getByText("交付结果.xlsx")).toBeInTheDocument();
});

it("shows a Hub voucher receipt after merging, without a separate send_file call", () => {
  const url = "file:///__bestfinance_delivered__/" + "d".repeat(64) + "/" + encodeURIComponent("凭证.xlsx");
  const output = JSON.stringify([
    { type: "data", name: "凭证.xlsx", source: { type: "url", url } },
    { type: "text", text: '{"status":"completed"}' },
  ]);
  const messages = AgentScopeRuntimeResponseBuilder.mergeToolMessages([
    { id: "start", type: "tool_call", content: [{ data: { name: "run_finance_voucher", call_id: "job", arguments: "{}" } }] },
    { id: "done", type: "tool_call_output", content: [{ data: { call_id: "job", state: "success", output } }] },
  ] as never);
  render(<ResponseArtifactList messages={messages} />);
  expect(screen.getByText("凭证.xlsx")).toBeInTheDocument();
});
