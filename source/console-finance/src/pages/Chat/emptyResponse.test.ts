import { describe, expect, it } from "vitest";
import {
  AgentScopeRuntimeMessageType as Type,
  AgentScopeRuntimeRunStatus as Status,
} from "@agentscope-ai/chat/lib/AgentScopeRuntimeWebUI/core/AgentScopeRuntime/types";
import {
  hasEmptyCompletedResponse,
  groupResponseMessages,
  countCollapsedSteps,
} from "./messageDisplay";
const reasoning = {
  id: "r",
  type: Type.REASONING,
  status: Status.Completed,
  content: [],
} as never;
const text = {
  id: "t",
  type: Type.MESSAGE,
  status: Status.Completed,
  content: [{ type: "text", text: "answer" }],
} as never;
describe("empty responses", () => {
  it("does not count or show empty completed thinking", () => {
    expect(countCollapsedSteps([reasoning])).toBe(0);
    expect(groupResponseMessages([reasoning], "result-only")).toEqual([]);
  });
  it("detects historical blank success", () =>
    expect(hasEmptyCompletedResponse(Status.Completed, [reasoning])).toBe(
      true,
    ));
  it("keeps active responses loading", () =>
    expect(hasEmptyCompletedResponse(Status.InProgress, [reasoning])).toBe(
      false,
    ));
  it("does not replace normal answers", () =>
    expect(hasEmptyCompletedResponse(Status.Completed, [reasoning, text])).toBe(
      false,
    ));
  it("does not replace approvals", () =>
    expect(
      hasEmptyCompletedResponse(Status.Completed, [
        { id: "a", type: Type.MCP_APPROVAL_REQUEST, content: [] } as never,
      ]),
    ).toBe(false));
});
