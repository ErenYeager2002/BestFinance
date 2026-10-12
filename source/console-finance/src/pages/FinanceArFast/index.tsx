import { useState, useEffect, useRef, useCallback } from "react";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Input,
  Space,
  Spin,
  Tabs,
  Tag,
  Progress,
  Table,
  Modal,
  Select,
} from "antd";
import { hostFetch } from "../../plugins/hostSdk/fetch";
import {
  FileSpreadsheet,
  CalendarDays,
  Download,
  RefreshCw,
} from "lucide-react";
import {
  BatchDateProgress,
  ResultOverview,
  CopyIdentifier,
  EmptyOutputs,
} from "./workbench-view";
import { createRequestId } from "./request-id";
import "./workbench.css";

type Material = {
  file_id: string;
  name: string;
  year?: number;
  selected?: boolean;
};
type Materials = Record<string, Material[]>;
type Artifact = { file_id?: string; name?: string };
export type Workflow = {
  id: string;
  reconciliation_date: string;
  state: string;
  stage: string;
  progress: number;
  progress_message: string;
  current_step?: string;
  current_step_label?: string;
  business_items_pending?: boolean | null;
  result_metrics?: Record<
    string,
    { state: string; value?: number | null; meaning?: string }
  >;
  result_summary?: Record<string, unknown>;
  error_message?: string;
  step_error?: string;
  step_error_detail?: Record<string, unknown>;
  artifacts: Artifact[];
  actions?: {
    id: string;
    name: string;
    state: string;
    error_message: string;
  }[];
};
export type Batch = {
  id: string;
  display_id: string;
  state: string;
  progress: number;
  progress_message: string;
  error_message?: string;
  workflows: Workflow[];
  reconciliation_dates: string[];
  fetched_data_available?: boolean;
  fetched_data_review_status?: string;
  can_retry?: boolean;
  retry_block_reason?: string;
  result_summary?: Record<string, unknown>;
  business_items_pending?: boolean | null;
  result_metrics?: Record<
    string,
    { state: string; value?: number | null; meaning?: string }
  >;
};
type Account = {
  user_id: string;
  username: string;
  display_name?: string;
  role: string;
};
type Submission = { request_id: string; dates: string[]; message?: string };

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await hostFetch("/ar-fast" + path, init);
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : JSON.stringify(data.detail ?? "请求失败"),
    );
  return data;
}
function post<T>(path: string, body: unknown = {}): Promise<T> {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
function year(file: Material) {
  const values = [
    ...new Set(file.name.match(/(?<!\d)(?:19|20)\d{2}(?!\d)/g) ?? []),
  ];
  return file.year ?? (values.length === 1 ? Number(values[0]) : undefined);
}
function dateRange(start: string, end: string): string[] {
  if (!start || !end || start > end) return [];
  const first = Date.parse(start + "T00:00:00Z"),
    last = Date.parse(end + "T00:00:00Z");
  if (!Number.isFinite(first + last) || last - first > 30 * 86400000) return [];
  return Array.from({ length: (last - first) / 86400000 + 1 }, (_, index) =>
    new Date(first + index * 86400000).toISOString().slice(0, 10),
  );
}
const stateNames: Record<string, string> = {
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  queued: "排队中",
  pending: "等待中",
  ready: "等待确认",
  paused: "已暂停",
};
const label = (state: string) => stateNames[state] ?? state;
const message = (error: unknown) =>
  error instanceof Error ? error.message : String(error);
const roles: [string, string][] = [
  ["profit_loss_ledgers", "盈亏核算表"],
  ["receipt_flow_table", "到账流转表"],
];

export default function FinancePage() {
  const [account, setAccount] = useState<Account | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [dataMigrated, setDataMigrated] = useState(true);
  const [reload, setReload] = useState(0);
  const [configured, setConfigured] = useState(false);
  useEffect(() => {
    let active = true;
    setLoading(true);
    api<{ connected: boolean; user: Account; data_migrated: boolean }>(
      "/connection",
    )
      .then((value) => {
        if (active) {
          setAccount(value.connected ? value.user : null);
          setDataMigrated(value.data_migrated);
          setError(value.connected ? "" : "核销工作区尚未就绪。");
        }
      })
      .catch((err) => {
        if (active) setError(message(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reload]);
  return (
    <div className="finance-ar-fast">
      <header className="finance-header">
        <div className="finance-header-copy">
          <h1>应收核销极速版</h1>
          <p className="finance-muted">
            选择材料与核销日期，集中查看日期进度、核销结果和任务产出。
          </p>
        </div>
        {account && (
          <div className="finance-account">
            <Tag color="green">BestFinance 工作区</Tag>
            <span>{account.display_name || account.username}</span>
          </div>
        )}
      </header>
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          action={
            <Button onClick={() => setReload((value) => value + 1)}>
              重试连接
            </Button>
          }
          style={{ marginBottom: 16 }}
        />
      )}
      {loading ? (
        <Spin />
      ) : (
        account && (
          <>
            {!dataMigrated && (
              <Alert
                type="info"
                showIcon
                message="本账号的核销材料与任务记录独立管理，请上传本次任务需要使用的材料。"
                style={{ marginBottom: 16 }}
              />
            )}
            <details className="finance-config" open={!configured}>
              <summary>
                智云连接与权限配置 ·{" "}
                {configured ? "当前账号已就绪" : "需要配置"}
              </summary>
              <BusinessConfiguration
                account={account}
                onConfigured={setConfigured}
              />
            </details>
            <Workbench
              key={account.user_id}
              ownerId={account.user_id}
              configured={configured}
            />
          </>
        )
      )}
    </div>
  );
}

function BusinessConfiguration({
  account,
  onConfigured,
}: {
  account: Account;
  onConfigured: (value: boolean) => void;
}) {
  const admin = account.role === "skill_admin";
  const [users, setUsers] = useState<
    {
      user_id: string;
      username: string;
      configured: boolean;
      enabled: boolean;
    }[]
  >([]);
  const [owner, setOwner] = useState(account.user_id);
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [configured, setConfigured] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    const state = await api<{ configured: boolean; can_run: boolean }>(
      "/configuration",
    );
    setConfigured(state.configured);
    onConfigured(state.configured && state.can_run);
    if (admin) setUsers(await api<typeof users>("/administration/users"));
  }, [admin, onConfigured]);
  useEffect(() => {
    void refresh().catch((err) => setError(message(err)));
  }, [account.user_id, refresh]);
  return (
    <section>
      <Card size="small" title="智云连接">
        {error && <Alert type="error" message={error} />}
        <Space wrap>
          <Tag color={configured ? "green" : "orange"}>
            {configured ? "当前账号已配置" : "当前账号尚未配置"}
          </Tag>
          {!configured && <span>请管理员配置智云账号后再启动核销。</span>}
          <Button
            onClick={() =>
              void refresh().catch((err) => setError(message(err)))
            }
          >
            刷新配置状态
          </Button>
        </Space>
        {admin && (
          <Space
            direction="vertical"
            style={{ display: "flex", marginTop: 12 }}
          >
            <Select
              aria-label="配置用户"
              value={owner}
              style={{ width: "100%" }}
              onChange={setOwner}
              options={users.map((user) => ({
                value: user.user_id,
                label: `${user.username} · ${
                  user.configured ? "已配置" : "未配置"
                }`,
              }))}
            />
            <Checkbox
              checked={
                users.find((user) => user.user_id === owner)?.enabled ?? false
              }
              disabled={busy}
              onChange={async (event) => {
                setBusy(true);
                setError("");
                try {
                  await api(
                    `/administration/users/${encodeURIComponent(
                      owner,
                    )}/permission`,
                    {
                      method: "PUT",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ enabled: event.target.checked }),
                    },
                  );
                  await refresh();
                } catch (err) {
                  setError(message(err));
                } finally {
                  setBusy(false);
                }
              }}
            >
              允许此用户使用核销工具
            </Checkbox>
            <Input
              aria-label="智云账号"
              placeholder="智云账号"
              autoComplete="off"
              value={login}
              onChange={(event) => setLogin(event.target.value)}
            />
            <Input.Password
              aria-label="智云密码"
              placeholder="智云密码"
              autoComplete="new-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
            <Button
              loading={busy}
              disabled={!login.trim() || !password || busy}
              onClick={async () => {
                setBusy(true);
                setError("");
                try {
                  await api(
                    `/administration/users/${encodeURIComponent(
                      owner,
                    )}/configuration`,
                    {
                      method: "PUT",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ account: login, password }),
                    },
                  );
                  setLogin("");
                  setPassword("");
                  await refresh();
                } catch (err) {
                  setError(message(err));
                } finally {
                  setBusy(false);
                }
              }}
            >
              保存智云配置
            </Button>
            <span className="finance-muted">
              为选定用户单独保存。列表包含已打开过核销工作区的用户。有未结束任务或调查时不能撤销授权；请先完成或按流程取消任务。
            </span>
          </Space>
        )}
      </Card>
    </section>
  );
}

function Workbench({
  configured,
  ownerId,
}: {
  configured: boolean;
  ownerId: string;
}) {
  const pendingKey = `bestfinance.ar.pending.${ownerId}`;
  const today = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
  }).format(new Date());
  const yesterday = new Date(Date.parse(today + "T00:00:00Z") - 86400000)
    .toISOString()
    .slice(0, 10);
  const [materials, setMaterials] = useState<Materials>({});
  const [materialId, setMaterialId] = useState<string | null>(null);
  const [materialVersion, setMaterialVersion] = useState<number | null>(null);
  const [nextPage, setNextPage] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [locked, setLocked] = useState(false);
  const [lockReason, setLockReason] = useState("");
  const [submissions, setSubmissions] = useState<Submission[]>([]);
  const [start, setStart] = useState(yesterday),
    [end, setEnd] = useState(yesterday);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [rerun, setRerun] = useState(true);
  const [busy, setBusy] = useState("");
  const busyRef = useRef(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("create");
  const [batches, setBatches] = useState<Batch[]>([]);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [batch, setBatch] = useState<Batch | null>(null);
  const selectedBatchId = useRef(
    new URL(window.location.href).searchParams.get("batch") ?? "",
  );
  const batchRequest = useRef(0);
  const dates = dateRange(start, end).filter(
    (item) => !excluded.includes(item),
  );
  const loadMaterials = useCallback(async (page = 1) => {
    const value = await api<{
      files: Materials;
      material_set_id: string | null;
      material_version: number | null;
      candidate_next_page: number | null;
    }>(`/materials?candidate_page=${page}`);
    setMaterials((current) =>
      page === 1
        ? value.files
        : Object.fromEntries(
            roles.map(([role]) => [
              role,
              [
                ...(current[role] ?? []),
                ...(value.files[role] ?? []).filter(
                  (file) =>
                    !(current[role] ?? []).some(
                      (item) => item.file_id === file.file_id,
                    ),
                ),
              ],
            ]),
          ),
    );
    setMaterialId(value.material_set_id);
    setMaterialVersion(value.material_version);
    setNextPage(value.candidate_next_page);
    const state = await api<{ locked: boolean; reason?: string }>(
      "/material-state",
    );
    setLocked(state.locked);
    setLockReason(state.reason ?? "");
  }, []);
  const loadSubmissions = useCallback(async () => {
    setSubmissions(await api<Submission[]>("/submissions"));
    const pending = localStorage.getItem(pendingKey);
    if (pending) {
      const receipt = JSON.parse(pending) as { request_id: string };
      const response = await hostFetch(
        `/ar-fast/submissions/${encodeURIComponent(receipt.request_id)}`,
      );
      if (response.status === 404) return;
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "上次提交查询失败");
      if (result.state === "started" && result.batch) {
        selectedBatchId.current = result.batch.id;
        batchRequest.current++;
        setBatch(result.batch);
        setTab("history");
        localStorage.removeItem(pendingKey);
      } else if (result.state === "rejected")
        localStorage.removeItem(pendingKey);
    }
  }, [pendingKey]);
  const loadHistory = useCallback(async (offset = 0) => {
    setBatches(await api<Batch[]>(`/batches?limit=20&offset=${offset}`));
    setHistoryOffset(offset);
  }, []);
  const refreshBatch = useCallback(async (id: string) => {
    const request = ++batchRequest.current;
    const value = await api<Batch>(`/batches/${encodeURIComponent(id)}`);
    if (selectedBatchId.current === id && request === batchRequest.current)
      setBatch(value);
    return value;
  }, []);
  useEffect(() => {
    let active = true;
    Promise.all([loadMaterials(), loadHistory(), loadSubmissions()])
      .then(async () => {
        const id = new URL(window.location.href).searchParams.get("batch");
        if (id && active) {
          await refreshBatch(id);
          setTab("history");
        }
      })
      .catch((err) => {
        if (active) setError(message(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [loadMaterials, loadHistory, loadSubmissions, refreshBatch]);
  const batchId = batch?.id;
  const batchState = batch?.state;
  useEffect(() => {
    if (
      !batchId ||
      ["succeeded", "failed", "cancelled"].includes(batchState ?? "")
    )
      return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const id = batchId;
    async function poll() {
      try {
        await refreshBatch(id);
      } catch (err) {
        if (active) setError(message(err));
      } finally {
        if (active) timer = setTimeout(poll, 5000);
      }
    }
    timer = setTimeout(poll, 5000);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [batchId, batchState, refreshBatch]);
  function select(role: string, target: Material) {
    if (role === "profit_loss_ledgers" && !year(target)) return;
    const checked = target.selected === false;
    setMaterials((current) => ({
      ...current,
      [role]: current[role].map((file) =>
        file.file_id === target.file_id
          ? { ...file, selected: checked }
          : checked &&
            (role !== "profit_loss_ledgers" || year(file) === year(target))
          ? { ...file, selected: false }
          : file,
      ),
    }));
  }
  async function upload(role: string, files: FileList | null) {
    if (!files?.length || busyRef.current) return;
    busyRef.current = true;
    setBusy("upload");
    setError("");
    try {
      for (const file of Array.from(files)) {
        const form = new FormData();
        form.set("role", role);
        form.set("upload", file);
        const value = await api<{ id: string; name: string }>("/uploads", {
          method: "POST",
          body: form,
        });
        setMaterials((current) => ({
          ...current,
          [role]: [
            ...(current[role] ?? []),
            { file_id: value.id, name: value.name, selected: false },
          ],
        }));
      }
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy("");
      busyRef.current = false;
    }
  }
  async function launch() {
    if (busyRef.current) return;
    const selected = Object.fromEntries(
      roles.map(([role]) => [
        role,
        (materials[role] ?? []).filter((item) => item.selected !== false),
      ]),
    );
    const years = selected.profit_loss_ledgers.map(year);
    if (
      !years.length ||
      years.some((value) => !value) ||
      new Set(years).size !== years.length
    ) {
      setError("请勾选盈亏表，同一年只能选一份，文件名需包含四位年份。");
      return;
    }
    if (selected.receipt_flow_table.length !== 1) {
      setError("请勾选唯一一份到账流转表。");
      return;
    }
    if (!dates.length || dates.some((value) => value > today)) {
      setError("请选择有效核销日期，最多 31 天，不能晚于今天。");
      return;
    }
    busyRef.current = true;
    setBusy("start");
    setError("");
    try {
      const payload = {
        reconciliation_dates: dates,
        expected_material_set_id: materialId,
        files: Object.fromEntries(
          roles.map(([role]) => [
            role,
            selected[role].map((file) => file.file_id),
          ]),
        ),
        rerun_successful_dates: rerun,
      };
      const saved = localStorage.getItem(pendingKey);
      const previous = saved
        ? (JSON.parse(saved) as { request_id: string; payload: typeof payload })
        : null;
      if (
        previous &&
        JSON.stringify(previous.payload) !== JSON.stringify(payload)
      )
        throw new Error(
          "上次提交尚未确认，请先刷新并核对原任务，不能更换材料后重复提交。",
        );
      const receipt = previous ?? { request_id: createRequestId(), payload };
      localStorage.setItem(pendingKey, JSON.stringify(receipt));
      const value = await post<Batch>("/batches", {
        ...payload,
        request_id: receipt.request_id,
      });
      localStorage.removeItem(pendingKey);
      selectedBatchId.current = value.id;
      batchRequest.current++;
      setBatch(value);
      setTab("history");
      const url = new URL(window.location.href);
      url.searchParams.set("batch", value.id);
      window.history.replaceState({}, "", url);
      await loadHistory();
    } catch (err) {
      setError(message(err));
      await loadSubmissions().catch((failure) =>
        setError(`${message(err)}；启动核实列表读取失败：${message(failure)}`),
      );
    } finally {
      setBusy("");
      busyRef.current = false;
    }
  }
  if (loading) return <Spin />;
  return (
    <>
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          style={{ marginBottom: 16 }}
        />
      )}
      {submissions.map((item) => (
        <Alert
          key={item.request_id}
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={`启动结果待核实：${item.dates.join("、")}`}
          description={
            <>
              <p>
                {item.message ||
                  "请在任务列表找到对应批次，选择后核实关联，避免重复启动。"}
              </p>
              <Button
                onClick={() => {
                  setTab("history");
                  void loadHistory().catch((err) => setError(message(err)));
                }}
              >
                查看任务列表
              </Button>{" "}
              <Button
                disabled={!batch || !!busy}
                onClick={() => {
                  if (!batch) return;
                  const selected = batch;
                  Modal.confirm({
                    title: `关联已创建的批次 ${selected.display_id}？`,
                    content:
                      "程序会核对账号、日期、原输入材料和创建时间。此操作不重跑、不写财务表。",
                    onOk: async () => {
                      setBusy("resolve");
                      try {
                        await post(`/submissions/${item.request_id}/resolve`, {
                          batch_id: selected.id,
                        });
                        await loadSubmissions();
                        setError("");
                      } catch (err) {
                        setError(message(err));
                      } finally {
                        setBusy("");
                      }
                    },
                  });
                }}
              >
                核实并关联当前批次
              </Button>
            </>
          }
        />
      ))}
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: "create",
            label: "核销工作台",
            children: (
              <div className="finance-grid">
                <Card
                  className="finance-card"
                  title={
                    <span>
                      <FileSpreadsheet
                        size={18}
                        style={{ verticalAlign: "middle", marginRight: 8 }}
                      />
                      任务材料{" "}
                      {materialVersion != null && <Tag>V{materialVersion}</Tag>}
                    </span>
                  }
                  extra={
                    <Button
                      size="small"
                      disabled={!!busy}
                      onClick={() =>
                        void loadMaterials().catch((err) =>
                          setError(message(err)),
                        )
                      }
                    >
                      刷新材料
                    </Button>
                  }
                >
                  {locked && (
                    <Alert
                      type="warning"
                      message={
                        lockReason ||
                        "当前材料暂不可修改；请等待原任务结束或按原平台提示处理。"
                      }
                    />
                  )}
                  {roles.map(([role, title]) => (
                    <section key={role} className="finance-material-section">
                      <h3>{title}</h3>
                      {(materials[role] ?? []).map((file) => (
                        <div key={file.file_id} className="finance-material">
                          <Checkbox
                            aria-label={file.name}
                            checked={file.selected !== false}
                            disabled={
                              !!busy ||
                              locked ||
                              (role === "profit_loss_ledgers" && !year(file))
                            }
                            onChange={() => select(role, file)}
                          >
                            {file.name}
                          </Checkbox>
                          {role === "profit_loss_ledgers" && (
                            <Tag>
                              {year(file) ? `${year(file)} 年` : "年份未识别"}
                            </Tag>
                          )}
                          <Button
                            type="text"
                            size="small"
                            disabled={!!busy || locked}
                            onClick={() =>
                              Modal.confirm({
                                title: `从材料候选移除 ${file.name}？`,
                                content: "沿用原平台的材料移除规则。",
                                onOk: async () => {
                                  try {
                                    await api(
                                      `/materials/${encodeURIComponent(
                                        file.file_id,
                                      )}`,
                                      { method: "DELETE" },
                                    );
                                    await loadMaterials();
                                  } catch (err) {
                                    setError(message(err));
                                  }
                                },
                              })
                            }
                          >
                            移除
                          </Button>
                        </div>
                      ))}
                      {!(materials[role] ?? []).length && (
                        <p className="finance-muted">尚无材料，请上传。</p>
                      )}
                      <div className="finance-upload">
                        <label className="finance-upload-button">
                          <FileSpreadsheet size={15} />
                          上传新表
                          <input
                            aria-label={`上传${title}`}
                            type="file"
                            accept=".xlsx,.xlsm,.xls"
                            multiple={role === "profit_loss_ledgers"}
                            disabled={!!busy || locked}
                            onChange={(event) => {
                              void upload(role, event.target.files);
                              event.target.value = "";
                            }}
                          />
                        </label>
                        <span className="finance-muted">
                          上传后勾选本次使用的文件
                        </span>
                      </div>
                    </section>
                  ))}
                  {nextPage && (
                    <Button
                      onClick={() =>
                        void loadMaterials(nextPage).catch((err) =>
                          setError(message(err)),
                        )
                      }
                    >
                      加载更多候选材料
                    </Button>
                  )}
                  <p className="finance-muted">
                    盈亏核算表每个年份最多选一份；到账流转表选一份。任务固定使用当前选择的材料版本。
                  </p>
                </Card>
                <Card
                  className="finance-card"
                  title={
                    <span className="finance-title">
                      <CalendarDays size={18} />
                      核销日期
                    </span>
                  }
                >
                  <Space
                    direction="vertical"
                    size="middle"
                    style={{ width: "100%" }}
                  >
                    <div className="finance-form-dates">
                      <label>
                        开始日期
                        <Input
                          type="date"
                          aria-label="开始日期"
                          value={start}
                          max={today}
                          onChange={(event) => {
                            setStart(event.target.value);
                            setExcluded([]);
                          }}
                        />
                      </label>
                      <label>
                        结束日期
                        <Input
                          type="date"
                          aria-label="结束日期"
                          value={end}
                          max={today}
                          onChange={(event) => {
                            setEnd(event.target.value);
                            setExcluded([]);
                          }}
                        />
                      </label>
                    </div>
                    <div className="finance-days">
                      {dateRange(start, end).map((value) => (
                        <Checkbox
                          key={value}
                          checked={!excluded.includes(value)}
                          onChange={(event) =>
                            setExcluded((current) =>
                              event.target.checked
                                ? current.filter((item) => item !== value)
                                : [...current, value],
                            )
                          }
                        >
                          {value}
                        </Checkbox>
                      ))}
                    </div>
                    {!dateRange(start, end).length && (
                      <Alert
                        type="warning"
                        message="日期范围需在 31 天以内，结束日期不能早于开始日期。"
                      />
                    )}
                    <Checkbox
                      checked={rerun}
                      onChange={(event) => setRerun(event.target.checked)}
                    >
                      重新核销所选已成功日期
                    </Checkbox>
                    <div className="finance-launch-footer">
                      <p className="finance-muted">
                        已选择 {dates.length}{" "}
                        天，按日期先后串行执行。使用智云重新取数。
                      </p>
                      <Button
                        type="primary"
                        size="large"
                        disabled={
                          !!busy ||
                          !configured ||
                          locked ||
                          !dates.length ||
                          submissions.length > 0
                        }
                        loading={busy === "start"}
                        onClick={() => void launch()}
                      >
                        开始核销
                      </Button>
                    </div>
                  </Space>
                </Card>
              </div>
            ),
          },
          {
            key: "history",
            label: "任务记录",
            children: (
              <>
                <section className="finance-row">
                  <h3>我的极速版任务</h3>
                  <Button
                    onClick={() =>
                      void loadHistory().catch((err) => setError(message(err)))
                    }
                  >
                    刷新任务列表
                  </Button>
                </section>
                <Select
                  aria-label="选择任务"
                  value={batch?.id}
                  placeholder="选择批次查看进度"
                  style={{ width: "100%", marginBottom: 16 }}
                  options={batches.map((value) => ({
                    value: value.id,
                    label: `${value.display_id} · ${label(value.state)} · ${
                      value.reconciliation_dates?.length
                        ? value.reconciliation_dates[0] +
                          " 至 " +
                          value.reconciliation_dates[
                            value.reconciliation_dates.length - 1
                          ]
                        : ""
                    }`,
                  }))}
                  onChange={(id) => {
                    selectedBatchId.current = id;
                    setBatch(null);
                    void refreshBatch(id).catch((err) =>
                      setError(message(err)),
                    );
                    const url = new URL(window.location.href);
                    url.searchParams.set("batch", id);
                    window.history.replaceState({}, "", url);
                  }}
                />
                <Space style={{ marginBottom: 16 }}>
                  <Button
                    disabled={!historyOffset}
                    onClick={() =>
                      void loadHistory(Math.max(0, historyOffset - 20)).catch(
                        (err) => setError(message(err)),
                      )
                    }
                  >
                    上一页
                  </Button>
                  <Button
                    onClick={() =>
                      void loadHistory(historyOffset + 20).catch((err) =>
                        setError(message(err)),
                      )
                    }
                  >
                    下一页
                  </Button>
                </Space>
                {batch && (
                  <BatchPanel
                    key={batch.id}
                    batch={batch}
                    refresh={() => refreshBatch(batch.id)}
                    onError={setError}
                  />
                )}
              </>
            ),
          },
          {
            key: "materials",
            label: "当前材料版本",
            children: (
              <MaterialVersions onRestored={loadMaterials} onError={setError} />
            ),
          },
        ]}
      />
    </>
  );
}

function BatchPanel({
  batch,
  refresh,
  onError,
}: {
  batch: Batch;
  refresh: () => Promise<Batch>;
  onError: (message: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"source" | "results" | null>(null);
  const [date, setDate] = useState(batch.reconciliation_dates?.[0] ?? "");
  const [category, setCategory] = useState("all");
  const [resultDate, setResultDate] = useState("");
  const [dataset, setDataset] = useState("ar_groups");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [ar, setAr] = useState(""),
    [so, setSo] = useState("");
  const [reload, setReload] = useState(0);
  const firstDate = batch.reconciliation_dates?.[0] ?? "";
  useEffect(() => {
    setMode(null);
    setResultDate("");
    setCategory("all");
    setPage(null);
    setOffset(0);
    setDate(firstDate);
  }, [batch.id, firstDate]);
  useEffect(() => {
    if (!mode) return;
    const controller = new AbortController();
    setLoading(true);
    setPage(null);
    const params = new URLSearchParams({
      offset: String(offset),
      limit: mode === "source" ? "50" : "20",
    });
    if (mode === "source") {
      params.set("reconciliation_date", date);
      params.set("dataset", dataset);
      params.set("query", query);
    } else {
      params.set("category", category);
      if (resultDate) params.set("reconciliation_date", resultDate);
    }
    api<Record<string, unknown>>(
      `/batches/${encodeURIComponent(batch.id)}/${
        mode === "source" ? "fetched-data" : "result-details"
      }?${params}`,
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted) setPage(value);
      })
      .catch((err) => {
        if (!controller.signal.aborted) onError(message(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [
    mode,
    batch.id,
    offset,
    date,
    dataset,
    query,
    category,
    resultDate,
    reload,
    onError,
  ]);
  async function act(action: string, workflowId?: string) {
    if (busy) return;
    setBusy(true);
    try {
      await post(
        workflowId
          ? `/workflows/${encodeURIComponent(workflowId)}/confirm-write`
          : `/batches/${encodeURIComponent(batch.id)}/actions/${action}`,
      );
      await refresh();
    } catch (err) {
      onError(message(err));
    } finally {
      setBusy(false);
    }
  }
  async function download(file: Artifact) {
    if (busy || !file.file_id) return;
    setBusy(true);
    try {
      const response = await hostFetch(
        `/ar-fast/batches/${encodeURIComponent(
          batch.id,
        )}/files/${encodeURIComponent(file.file_id)}/download`,
      );
      if (!response.ok) {
        const value = await response.json();
        throw new Error(value.detail || "下载失败");
      }
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.name || "result.xlsx";
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      onError(message(err));
    } finally {
      setBusy(false);
    }
  }
  const artifacts = [
    ...new Map(
      (batch.workflows ?? [])
        .flatMap((workflow) => workflow.artifacts ?? [])
        .filter((item) => item.file_id)
        .map((item) => [item.file_id, item]),
    ).values(),
  ].sort(
    (left, right) =>
      Number(!left.name?.includes("核销日清")) -
      Number(!right.name?.includes("核销日清")),
  );
  type Group = {
    id: string;
    ar: string;
    so: string;
    date: string;
    categories: string[];
    records: {
      record_id: string;
      sod: string;
      reason: string;
      final_state: string;
    }[];
  };
  const groups = (page?.groups ?? []) as Group[];
  const headers = (page?.headers ?? []) as string[];
  const rows = (page?.rows ?? []) as unknown[][];
  const datasets = [
    ...new Map(
      [
        { key: "ar_groups", label: "按回款查看" },
        { key: "payments", label: "回款记录" },
        { key: "orders", label: "订单交付" },
        { key: "writeoffs", label: "核销明细" },
        { key: "order_details", label: "订单明细" },
        ...((page?.datasets ?? []) as { key: string; label: string }[]),
      ].map((value) => [value.key, value]),
    ).values(),
  ];
  const dateStates = (page?.dates ?? []) as {
    date: string;
    state: string;
    message: string;
  }[];
  const writing = batch.workflows?.some(
    (workflow) => workflow.stage === "applying",
  );
  const pageSize = 20;
  const categoryLabels: Record<string, string> = {
    all: "全部",
    written: "已写入",
    skipped: "已跳过",
    hold: "挂账",
    conflict: "冲突",
    exception: "异常",
  };
  return (
    <>
      <Card
        className="finance-card finance-batch-header"
        title={batch.display_id}
        extra={
          <Tag
            color={
              batch.state === "failed"
                ? "error"
                : batch.state === "succeeded"
                ? "success"
                : "processing"
            }
          >
            {label(batch.state)}
          </Tag>
        }
      >
        <div className="finance-batch-heading">
          <div>
            <h2>批次总进度</h2>
            <p className="finance-muted">
              {batch.reconciliation_dates?.[0]} 至{" "}
              {
                batch.reconciliation_dates?.[
                  batch.reconciliation_dates.length - 1
                ]
              }{" "}
              · 共 {batch.reconciliation_dates?.length ?? 0} 个核销日
            </p>
          </div>
          <Space wrap>
            <Button
              icon={<RefreshCw size={14} />}
              onClick={() =>
                void refresh().catch((err) => onError(message(err)))
              }
            >
              刷新进度
            </Button>
            {batch.fetched_data_available && (
              <Button
                onClick={() => {
                  setOffset(0);
                  setDate(batch.reconciliation_dates?.[0] ?? "");
                  setMode("source");
                }}
              >
                查看本次取数
              </Button>
            )}
          </Space>
        </div>
        <Progress
          percent={batch.progress ?? 0}
          status={
            batch.state === "failed"
              ? "exception"
              : batch.state === "succeeded"
              ? "success"
              : "active"
          }
        />
        <p className="finance-muted">
          {batch.progress_message || "任务状态由后台持续更新。"}
        </p>
        {batch.error_message && (
          <Alert
            type="error"
            showIcon
            message={batch.error_message}
            style={{ marginTop: 12 }}
          />
        )}
        <div className="finance-actions">
          {!["succeeded", "failed", "cancelled"].includes(batch.state) && (
            <Button
              danger
              disabled={busy || writing}
              onClick={() =>
                Modal.confirm({
                  title: "确认取消整个批次？",
                  content: "未开始日期不再执行，当前原子动作不会被中途截断。",
                  onOk: () => act("cancel"),
                })
              }
            >
              {writing ? "正在写入，不能取消" : "取消任务"}
            </Button>
          )}
          {batch.can_retry && batch.state === "failed" && (
            <Button
              disabled={busy}
              onClick={() =>
                Modal.confirm({
                  title: "按原工作流恢复失败日期？",
                  content: "只在原服务允许恢复时继续，不会自动重跑成功日期。",
                  onOk: () => act("retry"),
                })
              }
            >
              从失败日期继续
            </Button>
          )}
          {(batch.workflows ?? []).some(
            (item) => item.stage === "awaiting_fetched_data_confirmation",
          ) &&
            batch.fetched_data_review_status !== "confirmed" && (
              <Button
                disabled={busy}
                onClick={() =>
                  Modal.confirm({
                    title: "确认取数完整，继续处理？",
                    content: "请先检查取数数据。",
                    onOk: () => act("confirm-data"),
                  })
                }
              >
                数据完整，继续处理
              </Button>
            )}
        </div>
        {batch.retry_block_reason && (
          <p className="finance-muted" style={{ marginTop: 10 }}>
            {batch.retry_block_reason}
          </p>
        )}
      </Card>
      <BatchDateProgress
        batch={batch}
        renderActions={(workflow) => (
          <>
            {workflow.stage === "awaiting_apply_confirmation" && (
              <Button
                disabled={busy}
                onClick={() =>
                  Modal.confirm({
                    title: "已检查核销日清，确认写入？",
                    content: "仍由既有工作流执行写前校验、工作副本写入与回读。",
                    onOk: () => act("confirm-write", workflow.id),
                  })
                }
              >
                确认写入
              </Button>
            )}
            {workflow.state === "failed" && (
              <FailureActions
                key={workflow.id}
                workflowId={workflow.id}
                refresh={refresh}
                onError={onError}
              />
            )}
          </>
        )}
      />
      <ResultOverview
        batch={batch}
        date={resultDate}
        onDate={(value) => {
          setResultDate(value);
          setOffset(0);
        }}
        category={category}
        onCategory={(value) => {
          setCategory(value);
          setOffset(0);
        }}
        onOpen={() => {
          setOffset(0);
          setMode("results");
        }}
      >
        {mode === "results" && (
          <section className="finance-result-detail" aria-label="核销订单明细">
            <div className="finance-row">
              <Select
                aria-label="结果类型"
                value={category}
                style={{ width: 160 }}
                options={Object.entries(categoryLabels).map(
                  ([value, text]) => ({ value, label: text }),
                )}
                onChange={(value) => {
                  setCategory(value);
                  setOffset(0);
                }}
              />
              <Button size="small" onClick={() => setMode(null)}>
                收起明细
              </Button>
            </div>
            {dateStates
              .filter((item) => item.message)
              .map((item) => (
                <Alert
                  key={item.date}
                  type={item.state === "unavailable" ? "warning" : "info"}
                  message={`${item.date}：${item.message}`}
                  style={{ marginTop: 10 }}
                />
              ))}
            {loading && (
              <div className="finance-empty" role="status">
                <Spin size="small" />
                正在读取核销明细…
              </div>
            )}
            {!loading && page && !groups.length && (
              <p className="finance-empty">
                {dateStates.length &&
                dateStates.every((item) =>
                  ["unavailable", "pending"].includes(item.state),
                )
                  ? "暂无可读取的最终明细。"
                  : "已读取日期中没有此类记录。"}
              </p>
            )}
            {groups.map((group) => (
              <div className="finance-result-group" key={group.id}>
                <div className="finance-result-identifiers">
                  <CopyIdentifier value={group.ar} label="AR 号" />
                  <CopyIdentifier value={group.so} label="SO 号" />
                  <span className="finance-muted">{group.date}</span>
                  <Space size={4} wrap>
                    {group.categories.map((value) => (
                      <Tag key={value}>{categoryLabels[value] ?? value}</Tag>
                    ))}
                  </Space>
                </div>
                {group.records.map((record) => (
                  <div className="finance-record" key={record.record_id}>
                    <div className="finance-row">
                      <CopyIdentifier value={record.sod} label="SOD 号" />
                      <span className="finance-muted">
                        {categoryLabels[record.final_state] ??
                          record.final_state}
                      </span>
                    </div>
                    <p>{record.reason}</p>
                  </div>
                ))}
              </div>
            ))}
            {page && (
              <div className="finance-pagination">
                <span className="finance-muted">
                  共 {String(page.total ?? 0)} 组 AR / SO
                </span>
                <Button
                  disabled={!offset || loading}
                  onClick={() => setOffset(Math.max(0, offset - pageSize))}
                >
                  上一页明细
                </Button>
                <Button
                  disabled={
                    loading || offset + pageSize >= Number(page.total ?? 0)
                  }
                  onClick={() => setOffset(offset + pageSize)}
                >
                  下一页明细
                </Button>
                <Button onClick={() => setReload((value) => value + 1)}>
                  刷新明细
                </Button>
              </div>
            )}
          </section>
        )}
      </ResultOverview>
      <Card
        className="finance-card"
        title={
          <span className="finance-title">
            <Download size={18} />
            批次产出{" "}
            <span className="finance-muted">{artifacts.length} 个文件</span>
          </span>
        }
      >
        {artifacts.length ? (
          <div className="finance-output-list">
            {artifacts.map((file) => (
              <Button
                icon={<FileSpreadsheet size={16} />}
                key={file.file_id}
                aria-label={`下载 ${file.name}`}
                disabled={busy}
                onClick={() => void download(file)}
              >
                {file.name || "下载产出文件"}
              </Button>
            ))}
          </div>
        ) : (
          <EmptyOutputs />
        )}
      </Card>
      <Modal
        title="查看本次取数"
        open={mode === "source"}
        onCancel={() => setMode(null)}
        footer={null}
        width="min(1200px, calc(100vw - 40px))"
        className="finance-data-dialog"
        destroyOnHidden
      >
        {mode === "source" && (
          <section className="finance-data-content">
            <div className="finance-row">
              <h3>智云取数数据</h3>
              <Button size="small" onClick={() => setMode(null)}>
                收起
              </Button>
            </div>
            <Space wrap style={{ marginBottom: 12 }}>
              {mode === "source" ? (
                <>
                  <Select
                    aria-label="取数日期"
                    value={date}
                    options={(batch.reconciliation_dates ?? []).map(
                      (value) => ({
                        value,
                        label: value,
                      }),
                    )}
                    onChange={(value) => {
                      setDate(value);
                      setOffset(0);
                    }}
                  />
                  {datasets.length > 0 && (
                    <Select
                      aria-label="数据集"
                      value={dataset}
                      options={datasets.map((value) => ({
                        value: value.key,
                        label: value.label,
                      }))}
                      onChange={(value) => {
                        setDataset(value);
                        setOffset(0);
                      }}
                    />
                  )}
                  <Input.Search
                    aria-label="搜索取数"
                    placeholder="搜索 AR、SO 或公司"
                    onSearch={(value) => {
                      setQuery(value);
                      setOffset(0);
                    }}
                  />
                </>
              ) : (
                <Select
                  aria-label="结果类型"
                  value={category}
                  options={[
                    ["all", "全部"],
                    ["written", "已写入"],
                    ["skipped", "已跳过"],
                    ["hold", "挂账"],
                    ["conflict", "冲突"],
                    ["exception", "异常"],
                  ].map(([value, text]) => ({ value, label: text }))}
                  onChange={(value) => {
                    setCategory(value);
                    setOffset(0);
                  }}
                />
              )}
            </Space>
            {loading && <Spin />}
            {dateStates
              .filter((item) => item.message)
              .map((item) => (
                <Alert
                  key={item.date}
                  type={item.state === "unavailable" ? "warning" : "info"}
                  message={`${item.date}：${item.message}`}
                  style={{ marginBottom: 8 }}
                />
              ))}
            {mode === "source" && headers.length > 0 && (
              <Table
                size="small"
                pagination={false}
                scroll={{ x: "max-content" }}
                dataSource={rows.map((values, index) => ({
                  key: `${offset}-${index}`,
                  values,
                }))}
                columns={headers.map((title, index) => ({
                  title,
                  key: String(index),
                  render: (_value: unknown, row: { values: unknown[] }) =>
                    typeof row.values[index] === "object"
                      ? JSON.stringify(row.values[index])
                      : String(row.values[index] ?? ""),
                }))}
              />
            )}
            {mode === "source" &&
              !headers.length &&
              Array.isArray(page?.ar_groups) && (
                <div>
                  {(page.ar_groups as Record<string, unknown>[]).map(
                    (group, index) => (
                      <details key={index}>
                        <summary>
                          {String(
                            group.ar_id ??
                              group.ar ??
                              `回款 ${offset + index + 1}`,
                          )}
                        </summary>
                        <pre>{JSON.stringify(group, null, 2)}</pre>
                      </details>
                    ),
                  )}
                </div>
              )}
            {page && (
              <Space style={{ marginTop: 12 }}>
                <span className="finance-muted">
                  共 {String(page.total ?? 0)} 条
                </span>
                <Button
                  disabled={!offset || loading}
                  onClick={() =>
                    setOffset(
                      Math.max(0, offset - (mode === "source" ? 50 : 20)),
                    )
                  }
                >
                  上一页明细
                </Button>
                <Button
                  disabled={
                    loading ||
                    offset + (mode === "source" ? 50 : 20) >=
                      Number(page.total ?? 0)
                  }
                  onClick={() =>
                    setOffset(offset + (mode === "source" ? 50 : 20))
                  }
                >
                  下一页明细
                </Button>
                <Button onClick={() => setReload((value) => value + 1)}>
                  刷新明细
                </Button>
              </Space>
            )}
            {mode === "source" && (
              <details style={{ marginTop: 16 }}>
                <summary>缺少数据时补取指定 AR / SO</summary>
                <Space
                  direction="vertical"
                  style={{ width: "100%", marginTop: 8 }}
                >
                  <Input
                    aria-label="补取 AR"
                    placeholder="AR 单号，多个用逗号分隔"
                    value={ar}
                    onChange={(event) => setAr(event.target.value)}
                  />
                  <Input
                    aria-label="补取 SO"
                    placeholder="SO 单号，多个用逗号分隔"
                    value={so}
                    onChange={(event) => setSo(event.target.value)}
                  />
                  <Button
                    disabled={busy || (!ar.trim() && !so.trim())}
                    onClick={() =>
                      Modal.confirm({
                        title: `补取 ${date} 的指定单号？`,
                        onOk: async () => {
                          setBusy(true);
                          try {
                            await post(
                              `/batches/${encodeURIComponent(
                                batch.id,
                              )}/supplement`,
                              {
                                reconciliation_date: date,
                                ar_ids: ar.split(/[,，\s]+/).filter(Boolean),
                                so_ids: so.split(/[,，\s]+/).filter(Boolean),
                              },
                            );
                            await refresh();
                            setReload((value) => value + 1);
                          } catch (err) {
                            onError(message(err));
                          } finally {
                            setBusy(false);
                          }
                        },
                      })
                    }
                  >
                    补取数据
                  </Button>
                </Space>
              </details>
            )}
          </section>
        )}
      </Modal>
    </>
  );
}

type MaterialVersion = {
  id: string;
  version: number;
  state: string;
  published_at: string;
  files: { role: string; name: string; sha256: string }[];
};

function MaterialVersions({
  onRestored,
  onError,
}: {
  onRestored: () => Promise<void>;
  onError: (value: string) => void;
}) {
  const [versions, setVersions] = useState<MaterialVersion[]>([]);
  const [busy, setBusy] = useState(false);
  async function load() {
    setBusy(true);
    try {
      setVersions(await api<MaterialVersion[]>("/material-versions"));
    } catch (err) {
      onError(message(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card
      title="当前保留的材料版本"
      extra={
        <Button loading={busy} onClick={() => void load()}>
          读取材料版本
        </Button>
      }
    >
      <p className="finance-muted">
        沿用原平台的保留规则：新批次成功后保留最新材料，失败不替换上次成功材料。已清理的旧文件不能恢复。
      </p>
      {versions.map((version) => (
        <Card
          size="small"
          key={version.id}
          title={`版本 ${version.version} · ${
            version.state === "current" ? "当前" : "保留版本"
          }`}
        >
          <p>{version.published_at}</p>
          {version.files.map((file) => (
            <p key={file.role + file.name}>
              {file.name}{" "}
              <span className="finance-muted">SHA-256：{file.sha256}</span>
            </p>
          ))}
          {version.state !== "current" && (
            <Button
              disabled={busy}
              onClick={() =>
                Modal.confirm({
                  title: `恢复材料版本 ${version.version}？`,
                  content:
                    "程序会重新检查文件及活动任务，不会覆盖正在写入的材料。",
                  onOk: async () => {
                    await post(
                      `/material-versions/${encodeURIComponent(
                        version.id,
                      )}/restore`,
                    );
                    await onRestored();
                    await load();
                  },
                })
              }
            >
              恢复保留材料
            </Button>
          )}
        </Card>
      ))}
    </Card>
  );
}

type RecoveryEvidence = {
  allowed: boolean;
  reason: string;
  failed_action_id: string;
  checkpoint_fingerprint: string;
  summary?: Record<string, unknown>;
};
type ExecutionEvidence = {
  recovery_allowed: boolean;
  recovery_reason: string;
  recovery_failed_action_id: string;
  checkpoint_fingerprint: string;
  phases: { name: string; investigation?: RecoveryEvidence }[];
};

function FailureActions({
  workflowId,
  refresh,
  onError,
}: {
  workflowId: string;
  refresh: () => Promise<Batch>;
  onError: (value: string) => void;
}) {
  const [execution, setExecution] = useState<ExecutionEvidence | null>(null);
  const [abandonment, setAbandonment] = useState<RecoveryEvidence | null>(null);
  const [busy, setBusy] = useState(false);
  const prefix = `/workflows/${encodeURIComponent(workflowId)}`;
  async function load() {
    setBusy(true);
    try {
      const [state, abandon] = await Promise.all([
        api<ExecutionEvidence>(`${prefix}/execution`),
        api<RecoveryEvidence>(`${prefix}/abandonment`),
      ]);
      setExecution(state);
      setAbandonment(abandon);
    } catch (err) {
      onError(message(err));
    } finally {
      setBusy(false);
    }
  }
  const investigation = execution?.phases
    .map((phase) => phase.investigation)
    .find((item) => item?.failed_action_id);
  function confirm(action: string, title: string, body: unknown) {
    Modal.confirm({
      title,
      content:
        action === "abandonment"
          ? "只封存本日未发布结果，保留已经成功发布的日期；不会将整批回滚到最初文件。"
          : "按服务器核验的原失败记录执行，不会自动重跑整批。",
      onOk: async () => {
        setBusy(true);
        try {
          await post(`${prefix}/${action}`, body);
          await refresh();
          await load();
        } catch (err) {
          onError(message(err));
        } finally {
          setBusy(false);
        }
      },
    });
  }
  return (
    <Space direction="vertical" style={{ display: "flex", marginTop: 12 }}>
      <Button loading={busy} onClick={() => void load()}>
        核查失败与恢复
      </Button>
      {execution && (
        <>
          <Alert
            type={execution.recovery_allowed ? "info" : "warning"}
            message={execution.recovery_reason || "尚无可恢复的执行证据。"}
          />
          {execution.recovery_allowed && (
            <Button
              disabled={busy}
              onClick={() =>
                confirm("execution/recover", "继续已核实的未完成阶段？", {
                  failed_action_id: execution.recovery_failed_action_id,
                  checkpoint_fingerprint: execution.checkpoint_fingerprint,
                })
              }
            >
              安全恢复当前阶段
            </Button>
          )}
          {investigation && (
            <>
              <p>{investigation.reason}</p>
              {investigation.allowed && (
                <Button
                  disabled={busy}
                  onClick={() =>
                    confirm("execution/investigate", "调查原写入结果？", {
                      failed_action_id: investigation.failed_action_id,
                      checkpoint_fingerprint:
                        investigation.checkpoint_fingerprint,
                    })
                  }
                >
                  调查写入结果
                </Button>
              )}
              {investigation.summary && (
                <pre>{JSON.stringify(investigation.summary, null, 2)}</pre>
              )}
            </>
          )}
        </>
      )}
      {abandonment && (
        <>
          <p>{abandonment.reason}</p>
          {abandonment.allowed && (
            <Button
              danger
              disabled={busy}
              onClick={() =>
                confirm("abandonment", "放弃本日未发布结果？", {
                  checkpoint_fingerprint: abandonment.checkpoint_fingerprint,
                })
              }
            >
              放弃本日未发布结果
            </Button>
          )}
        </>
      )}
    </Space>
  );
}
