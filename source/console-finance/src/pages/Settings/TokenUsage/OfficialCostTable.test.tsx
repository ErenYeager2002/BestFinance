import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { OfficialCostTable } from "./OfficialCostTable";
import type { TokenUsageReportRecord } from "../../../api/types/tokenUsage";
vi.mock("@agentscope-ai/design", () => ({ Card: ({ title, children }: any) => <section>{title}{children}</section> }));
const record: TokenUsageReportRecord = {
  date: "2026-10-12", provider_id: "stepfun", model: "step-3.7-flash", agent_id: "default",
  prompt_tokens: 1000000, completion_tokens: 100000, cache_read_tokens: 200000,
  cache_write_tokens: 0, cache_eligible_input_tokens: 1000000, cache_observed_calls: 1,
  call_count: 1, user_id: "self", username: "Me",
};
describe("Official costs", () => {
  it("hides amounts entirely when no exact official billing basis exists", () => {
    const { container } = render(<OfficialCostTable records={[record]} showUser={false} />);
    expect(container).toBeEmptyDOMElement();
  });
  it("shows precise money and source only for priced records", () => {
    render(<OfficialCostTable showUser records={[{ ...record, official_cost: {
      amount: "1.944", currency: "CNY", source_url: "https://platform.stepfun.com/docs/zh/guides/pricing/details.md",
      checked_at: "2026-10-12T00:00:00Z", basis: "current_official_reference",
    } }, { ...record, model: "unknown-model" }]} />);
    expect(screen.getByText("¥ 1.944")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "https://platform.stepfun.com/docs/zh/guides/pricing/details.md");
    expect(screen.queryByText("unknown-model")).not.toBeInTheDocument();
  });
});
