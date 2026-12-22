import { Table, Typography } from "antd";
import { Card } from "@agentscope-ai/design";
import type { TokenUsageReportRecord } from "../../../api/types/tokenUsage";

export function OfficialCostTable({ records, showUser }: {
  records: TokenUsageReportRecord[];
  showUser: boolean;
}) {
  const rows = records.filter((row) => row.official_cost).map((row, index) => ({
    ...row, key: `${row.user_id}-${row.date}-${index}`,
  }));
  if (!rows.length) return null;
  return (
    <Card title="官方价格费用估算">
      <Typography.Paragraph type="secondary">
        按当前官网单价与已记录的 Token 用量计算，仅列出计费信息完整的记录；不代表账户实际账单。
        无官方价格或无法确定计费条件的记录不显示金额。
      </Typography.Paragraph>
      <Table
        size="small"
        dataSource={rows}
        pagination={{ pageSize: 10, hideOnSinglePage: true }}
        scroll={{ x: 680 }}
        columns={[
          ...(showUser ? [{ title: "用户", dataIndex: "username" }] : []),
          { title: "日期", dataIndex: "date" },
          { title: "模型", dataIndex: "model" },
          { title: "智能体", dataIndex: "agent_id" },
          { title: "金额（人民币）", key: "amount", render: (_, row) =>
            `¥ ${Number(row.official_cost!.amount).toLocaleString("zh-CN", { maximumFractionDigits: 9 })}` },
          { title: "价格依据", key: "source", render: (_, row) => (
            <a href={row.official_cost!.source_url} target="_blank" rel="noreferrer">
              官网定价 · {row.official_cost!.checked_at.slice(0, 10)}
            </a>
          ) },
        ]}
      />
    </Card>
  );
}
