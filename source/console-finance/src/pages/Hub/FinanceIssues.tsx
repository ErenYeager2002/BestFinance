import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert, App, Button, Input, Select, Space, Table, Tabs, Tag, Typography,
} from "antd";
import { RefreshCw } from "lucide-react";
import { hubApi, type FinanceIssue, type FinanceRelease } from "../../api/modules/hub";
import styles from "./financeConfig.module.less";

const date = (value: string) => new Date(value).toLocaleString("zh-CN", { hour12: false });

export default function FinanceIssues({ refresh }: { refresh: number }) {
  const { message, modal } = App.useApp();
  const [issues, setIssues] = useState<FinanceIssue[]>([]);
  const [releases, setReleases] = useState<FinanceRelease[]>([]);
  const [status, setStatus] = useState<FinanceIssue["status"] | "all">("open");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const load = useCallback(async () => {
    const request = ++sequence.current;
    setLoading(true);
    try {
      const data = await hubApi.getFinanceIssues();
      if (request !== sequence.current) return;
      setIssues(data.items);
      setReleases(data.releases);
      setError("");
    } catch {
      if (request === sequence.current) setError("读取问题和版本失败，请刷新重试。");
    } finally {
      if (request === sequence.current) setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
    return () => { sequence.current += 1; };
  }, [load, refresh]);

  const mutate = async (save: () => Promise<void>, success: string) => {
    setSaving(true);
    try {
      await save();
      message.success(success);
    } catch (reason) {
      message.error(reason instanceof Error ? reason.message : "操作失败，请核实当前状态。");
    } finally {
      await load();
      setSaving(false);
    }
  };
  const selectRelease = (target: FinanceRelease) => {
    const current = releases.find((row) => row.active && row.skill === target.skill);
    modal.confirm({
      title: "确认切换财务技能版本？",
      content: (
        <div style={{ overflowWrap: "anywhere" }}>
          <p>{target.skill} 将从 {current?.version || "未启用"} 切换至 {target.version}。</p>
          <p>目标版本的 SHA-256 校验值</p>
          <code>{target.digest}</code>
          <p>切换会影响使用此技能的新任务。已完成的制证结果不会重做。</p>
        </div>
      ),
      okText: "确认切换",
      cancelText: "取消",
      onOk: () => mutate(
        () => hubApi.activateFinanceRelease(target.digest, current?.digest ?? null),
        "已切换技能版本",
      ),
    });
  };

  const needle = query.trim().toLowerCase();
  const filtered = issues.filter((row) =>
    (status === "all" || row.status === status) &&
    [row.id, row.user_id, row.username, row.skill, row.version, row.kind, row.message, row.job_id]
      .join(" ").toLowerCase().includes(needle),
  );
  const busy = saving || loading;
  const openCount = issues.filter((item) => item.status === "open").length;
  const current = releases.filter((item) => item.active);
  return (
    <section className={styles.root}>
      <div className={styles.header}>
        <div>
          <h1>财务技能问题</h1>
          <p>按账号、任务和版本排查问题。标记为已解决只更新处理状态，不会重新执行任务。</p>
        </div>
        <Button icon={<RefreshCw size={15} />} onClick={load} disabled={busy}>刷新</Button>
      </div>
      {error ? <Alert showIcon type="error" message={error} /> : (
        <>
          <div className={styles.status}>
            <span>当前版本</span>
            {current.map((row) => (
              <Tag key={row.digest} color="success" title={row.digest}>
                {row.skill} · {row.version} · {row.digest.slice(0, 12)}
              </Tag>
            ))}
            {!loading && current.length === 0 && <Tag>未启用</Tag>}
          </div>
          <Tabs items={[
            {
              key: "issues",
              label: `问题记录 · ${openCount} 待处理`,
              children: (
                <>
                  <div className={styles.filters}>
                    <Select
                      aria-label="处理状态"
                      value={status}
                      onChange={setStatus}
                      options={[
                        { value: "open", label: "待处理" },
                        { value: "resolved", label: "已解决" },
                        { value: "all", label: "全部状态" },
                      ]}
                    />
                    <Input allowClear placeholder="搜索账号、任务、技能或问题"
                      value={query} onChange={(event) => setQuery(event.target.value)} />
                  </div>
                  <Table<FinanceIssue>
                    size="small" rowKey="id" loading={busy} dataSource={filtered}
                    scroll={{ x: 900 }} pagination={{ pageSize: 10, showSizeChanger: false }}
                    locale={{ emptyText: "当前筛选条件下没有问题记录" }}
                    columns={[
                      {
                        title: "账号 / 时间", width: 180,
                        render: (_, row) => (
                          <div style={{ overflowWrap: "anywhere" }}>
                            {row.username || row.user_id}
                            <div className={styles.filename}>{date(row.created_at)}</div>
                          </div>
                        ),
                      },
                      {
                        title: "技能 / 版本", width: 190,
                        render: (_, row) => <div>{row.skill}<div className={styles.filename}>{row.version}</div></div>,
                      },
                      {
                        title: "问题详情",
                        render: (_, row) => (
                          <div style={{ overflowWrap: "anywhere" }}>
                            <strong>#{row.id} · {row.kind}</strong>
                            <div>{row.message || "未记录详细原因"}</div>
                            {row.job_id && (
                              <Typography.Text type="secondary" copyable={{ text: row.job_id }}>
                                任务 {row.job_id}
                              </Typography.Text>
                            )}
                          </div>
                        ),
                      },
                      {
                        title: "处理状态", width: 106,
                        render: (_, row) => row.status === "open"
                          ? <Tag color="warning">待处理</Tag>
                          : <Tag color="success" title={date(row.updated_at)}>已解决</Tag>,
                      },
                      {
                        title: "操作", width: 112,
                        render: (_, row) => {
                          const next = row.status === "open" ? "resolved" : "open";
                          return (
                            <Button type="link" size="small" disabled={busy}
                              onClick={() => mutate(() => hubApi.setFinanceIssueStatus(row.id, next), "已更新处理状态")}>
                              {next === "resolved" ? "标记已解决" : "重新打开"}
                            </Button>
                          );
                        },
                      },
                    ]}
                  />
                  <p className={styles.note}>显示最近 200 条记录中符合条件的 {filtered.length} 条。</p>
                </>
              ),
            },
            {
              key: "releases",
              label: "版本管理",
              children: (
                <>
                  <p className={styles.note}>仅可切换至已验证的版本。需要回退时，选择之前的版本并确认校验值。</p>
                  <Table<FinanceRelease>
                    rowKey="digest" loading={busy} dataSource={releases} scroll={{ x: 750 }}
                    locale={{ emptyText: "暂无已验证的版本" }}
                    columns={[
                      {
                        title: "技能 / 版本",
                        render: (_, row) => <Space direction="vertical" size={2}>{row.skill}<strong>{row.version}</strong></Space>,
                      },
                      { title: "登记时间", width: 190, render: (_, row) => date(row.created_at) },
                      {
                        title: "SHA-256 校验值", width: "40%",
                        render: (_, row) => <Typography.Text copyable code style={{ overflowWrap: "anywhere" }}>{row.digest}</Typography.Text>,
                      },
                      {
                        title: "操作", width: 124,
                        render: (_, row) => row.active ? <Tag color="success">当前使用</Tag> : (
                          <Button disabled={busy} onClick={() => selectRelease(row)}>切换至此版</Button>
                        ),
                      },
                    ]}
                  />
                </>
              ),
            },
          ]} />
        </>
      )}
    </section>
  );
}
