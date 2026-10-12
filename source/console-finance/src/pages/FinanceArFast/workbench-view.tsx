import { useState, type ReactNode } from "react";
import { Card, Progress, Select, Tag, Button } from "antd";
import {
  CalendarDays,
  Check,
  CircleDot,
  Clock3,
  FileSpreadsheet,
} from "lucide-react";
import { workflowFlow, workflowSummaryFlow } from "./workflow-flow";
import { copyNumber } from "./copy-number";
import type { Batch, Workflow } from "./index";

const statuses: Record<string, string> = {
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  queued: "未开始",
  pending: "未开始",
  ready: "等待中",
  paused: "已暂停",
  cancelling: "正在取消",
};
const status = (state: string) => statuses[state] ?? state;
const colors: Record<string, string> = {
  running: "processing",
  succeeded: "success",
  failed: "error",
  cancelled: "default",
  paused: "warning",
};
const percent = (value: number | undefined) =>
  Math.max(0, Math.min(100, Number.isFinite(value) ? value! : 0));

export function BatchDateProgress({
  batch,
  renderActions,
}: {
  batch: Batch;
  renderActions: (workflow: Workflow) => ReactNode;
}) {
  const [chosen, setChosen] = useState("");
  const dates = [
    ...new Set([
      ...(batch.reconciliation_dates ?? []),
      ...(batch.workflows ?? []).map((w) => w.reconciliation_date),
    ]),
  ].sort();
  const preferred =
    batch.workflows?.find((w) => w.state === "failed") ??
    batch.workflows?.find((w) => w.state === "running") ??
    batch.workflows?.find(
      (w) => !["succeeded", "cancelled"].includes(w.state),
    ) ??
    batch.workflows?.[batch.workflows.length - 1];
  const selected = dates.includes(chosen)
    ? chosen
    : preferred?.reconciliation_date ?? dates[0] ?? "";
  const workflow = batch.workflows?.find(
    (w) => w.reconciliation_date === selected,
  );
  const waiting =
    !workflow ||
    (["queued", "pending", "ready", "paused"].includes(workflow.state) &&
      !workflow.progress);
  const progress = waiting ? 0 : percent(workflow?.progress);
  const input = workflow ?? {
    state: "queued",
    stage: "queued",
    progress: 0,
    actions: batch.workflows?.flatMap((w) => w.actions ?? []),
  };
  const nodes = workflowFlow(input).map((n) =>
    waiting ? { ...n, state: "pending" as const } : n,
  );
  const groups = workflowSummaryFlow(input).map((n) =>
    waiting ? { ...n, state: "pending" as const } : n,
  );
  const current = waiting
    ? batch.state === "cancelled"
      ? "批次已取消，这一天不会继续执行。"
      : batch.state === "failed"
      ? "前置日期失败，这一天尚未开始。"
      : "这一天尚未开始，等待前置日期完成。"
    : workflow?.current_step_label ||
      workflow?.progress_message ||
      status(workflow?.state ?? "queued");
  return (
    <div className="finance-batch-grid">
      <Card
        className="finance-card finance-date-card"
        title={
          <span className="finance-title">
            <CalendarDays size={18} />
            日期任务 <span className="finance-muted">{dates.length} 天</span>
          </span>
        }
      >
        <div
          role="list"
          aria-label="批次日期任务列表"
          className="finance-date-list"
        >
          {dates.map((date, index) => {
            const item = batch.workflows?.find(
              (w) => w.reconciliation_date === date,
            );
            const value = percent(item?.progress);
            const state = item?.state ?? "queued";
            return (
              <div role="listitem" key={date}>
                <button
                  type="button"
                  aria-label={`查看 ${date} 进度`}
                  aria-pressed={selected === date}
                  className={`finance-date-item ${
                    selected === date ? "is-selected" : ""
                  }`}
                  onClick={() => setChosen(date)}
                >
                  <div className="finance-row">
                    <span className="finance-muted">第 {index + 1} 天</span>
                    <Tag color={colors[state]}>{status(state)}</Tag>
                  </div>
                  <div className="finance-row">
                    <strong>{date}</strong>
                    <span className="finance-percent">{value}%</span>
                  </div>
                  <Progress
                    percent={value}
                    showInfo={false}
                    size="small"
                    status={
                      state === "failed"
                        ? "exception"
                        : state === "succeeded"
                        ? "success"
                        : "normal"
                    }
                  />
                  {state === "running" && (
                    <span className="finance-muted">
                      {item?.current_step_label || "后台处理中"}
                    </span>
                  )}
                </button>
              </div>
            );
          })}
          {!dates.length && <p className="finance-empty">尚未登记核销日期。</p>}
        </div>
      </Card>
      <section
        role="region"
        aria-label="日期进度"
        className="finance-date-detail"
      >
        <Card
          className="finance-card"
          title={
            <span className="finance-title">
              <CircleDot size={18} />
              日期进度{" "}
              <span className="finance-muted">
                {selected || "尚未选择日期"}
              </span>
            </span>
          }
          extra={
            <Tag color={colors[workflow?.state ?? "queued"]}>
              {waiting ? "未开始" : status(workflow?.state ?? "queued")}
            </Tag>
          }
        >
          <div className="finance-row">
            <p className="finance-current-step">{current}</p>
            <strong>{progress}%</strong>
          </div>
          <div aria-label={`任务进度 ${progress}%`}>
            <Progress
              percent={progress}
              showInfo={false}
              status={
                workflow?.state === "failed"
                  ? "exception"
                  : workflow?.state === "succeeded"
                  ? "success"
                  : "normal"
              }
            />
          </div>
          <ol className="finance-step-strip" aria-label="任务五组流程">
            {groups.map((group, index) => (
              <li key={group.key} className={`is-${group.state}`}>
                <span className="finance-step-icon">
                  {group.state === "complete" ? <Check size={15} /> : index + 1}
                </span>
                <span>{group.label}</span>
              </li>
            ))}
          </ol>
          <details open className="finance-step-details">
            <summary>查看细分步骤</summary>
            <ol className="finance-step-grid" aria-label="任务细分流程">
              {nodes.map((node, index) => (
                <li key={node.key} className={`is-${node.state}`}>
                  <span className="finance-step-icon">
                    {node.state === "complete" ? (
                      <Check size={13} />
                    ) : node.state === "active" ? (
                      <CircleDot size={13} />
                    ) : node.state === "error" ? (
                      "!"
                    ) : (
                      index + 1
                    )}
                  </span>
                  <span>{node.label}</span>
                  <small>
                    {node.state === "complete"
                      ? "已完成"
                      : node.state === "active"
                      ? "执行中"
                      : node.state === "error"
                      ? "失败"
                      : "未开始"}
                  </small>
                </li>
              ))}
            </ol>
          </details>
          {workflow && (workflow.error_message || workflow.step_error) && (
            <div className="finance-error" role="alert">
              <strong>任务在此步骤中断</strong>
              <p>{workflow.step_error || workflow.error_message}</p>
            </div>
          )}
          {workflow?.step_error_detail &&
            Object.keys(workflow.step_error_detail).length > 0 && (
              <details className="finance-error-details">
                <summary>错误详情</summary>
                <pre>{JSON.stringify(workflow.step_error_detail, null, 2)}</pre>
              </details>
            )}
          {workflow && renderActions(workflow)}
        </Card>
      </section>
    </div>
  );
}

const metrics = [
  ["ledger_written", "written", "已写入", "今天要填"],
  ["ledger_final_skipped", "skipped", "已跳过", "已填过·跳过"],
  ["unallocated_pending", "hold", "挂账", "挂账待办"],
  ["conflicts_pending", "conflict", "冲突", "冲突·需你定"],
  ["exceptions", "exception", "异常", "异常"],
] as const;
type Source = Pick<Batch, "result_metrics" | "result_summary">;
function metric(source: Source | undefined, key: string, legacy: string) {
  const item = source?.result_metrics?.[key];
  if (item?.state === "value" && typeof item.value === "number")
    return { value: String(item.value), known: true, count: item.value };
  if (item)
    return {
      value:
        item.state === "read_failed"
          ? "读取失败"
          : item.state === "not_applicable"
          ? "不适用"
          : "尚无完整结果",
      known: false,
      count: 0,
    };
  const value = source?.result_summary?.[legacy];
  return typeof value === "number"
    ? { value: String(value), known: true, count: value }
    : { value: "尚无完整结果", known: false, count: 0 };
}
export function ResultOverview({
  batch,
  date,
  onDate,
  category,
  onCategory,
  onOpen,
  children,
}: {
  batch: Batch;
  date: string;
  onDate: (value: string) => void;
  category: string;
  onCategory: (value: string) => void;
  onOpen: () => void;
  children: ReactNode;
}) {
  const source = date
    ? batch.workflows?.find((w) => w.reconciliation_date === date)
    : batch;
  const final = source?.result_metrics?.ledger_written !== undefined;
  const definitions = metrics.map(([key, filter, title, legacy]) => ({
    key:
      !final && filter === "written"
        ? "ledger_to_fill"
        : !final && filter === "skipped"
        ? "ledger_skipped"
        : key,
    filter,
    title: !final && filter === "written" ? "待写入" : title,
    legacy,
  }));
  const pending = source?.business_items_pending;
  const hasPending = pending === true;
  const known = typeof pending === "boolean";
  const emptyDay = source?.result_metrics?.confirmed_empty_day?.value === 1;
  return (
    <section role="region" aria-label="本批次核销结果">
      <Card
        className="finance-card"
        title={
          <span className="finance-title">
            <FileSpreadsheet size={18} />
            本批次核销结果
          </span>
        }
      >
        <div className="finance-result-heading">
          <div>
            <span className="finance-muted">结果范围</span>
            <Select
              aria-label="核销结果日期"
              value={date}
              onChange={onDate}
              className="finance-result-date"
              options={[
                { value: "", label: "全部日期（汇总）" },
                ...(batch.reconciliation_dates ?? []).map((value) => ({
                  value,
                  label: value,
                })),
              ]}
            />
          </div>
          <div className="finance-result-status">
            <Tag color={hasPending ? "warning" : known ? "success" : "default"}>
              {hasPending
                ? "有待处理项"
                : known
                ? "无待处理项"
                : "待处理项待核实"}
            </Tag>
            <Tag>{date ? "本日" : "本批次"}</Tag>
          </div>
        </div>
        <div className="finance-metrics">
          {definitions.map((item) => {
            const value = metric(source, item.key, item.legacy);
            return (
              <button
                type="button"
                key={item.filter}
                aria-label={`展开${item.title}明细`}
                aria-pressed={category === item.filter}
                className={`finance-metric finance-metric-${item.filter} ${
                  category === item.filter ? "is-selected" : ""
                }`}
                onClick={() => {
                  onCategory(item.filter);
                  onOpen();
                }}
              >
                <span>
                  {item.title}
                  <span aria-hidden="true">↗</span>
                </span>
                <strong>{emptyDay ? "0" : value.value}</strong>
              </button>
            );
          })}
        </div>
        {emptyDay && <p className="finance-muted">当日无核销记录</p>}
        <div className="finance-result-bottom">
          <span className="finance-muted">
            汇总按记录计数，明细按 AR / SO 合并。
          </span>
          <Button onClick={onOpen}>查看核销结果</Button>
        </div>
        {children}
      </Card>
    </section>
  );
}

export function CopyIdentifier({
  value,
  label,
}: {
  value: string;
  label: string;
}) {
  const [notice, setNotice] = useState("");
  if (!value) return <span className="finance-muted">{label} 未识别</span>;
  return (
    <span className="finance-copy">
      <button
        type="button"
        className="finance-identifier"
        aria-label={`复制${label} ${value}`}
        title="点击复制"
        onClick={async (event) => {
          const target = event.currentTarget;
          const copied = await copyNumber(value, target);
          setNotice(copied ? "已复制" : "已选中编号，请按 Ctrl+C 或长按复制");
        }}
      >
        {value}
      </button>
      {notice && (
        <span role="status" className="finance-muted">
          {notice}
        </span>
      )}
    </span>
  );
}

export function EmptyOutputs() {
  return (
    <p className="finance-empty">
      <Clock3 size={18} />
      当前批次还没有可下载的产出文件。
    </p>
  );
}
