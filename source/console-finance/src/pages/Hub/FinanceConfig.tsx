import { useCallback, useEffect, useMemo, useState } from "react";
import { Alert, App, Button, Card, Empty, Form, Input, Modal, Select, Space, Spin, Switch, Tabs, Tag, Upload } from "antd";
import { Database, FileSliders, RefreshCw, Upload as UploadIcon } from "lucide-react";
import { getApiToken, getApiUrl } from "../../api/config";
import styles from "./financeConfig.module.less";

type Connection = { id: string; title: string; fields: string[]; required: string[]; skills: string[]; enabled: boolean; configured_fields: string[]; filename: string; values?: Record<string, string> };
type ConfigFile = { skill: string; display_name: string; path: string; size: number; customized: boolean };
type Data = { revision: number; connections: Connection[]; files: ConfigFile[]; unresolved_files: string[]; runtimes: { id: string; username: string; pending: boolean; state: string }[] };
const labels: Record<string, string> = { username: "登录账号", password: "登录密码", base: "智云网址（可选）", app_id: "智云应用 ID（可选）", server: "SMTP 服务器", port: "SMTP SSL 端口", sender_email: "发件邮箱", sender_name: "发件人名称", imap_server: "IMAP 服务器", imap_port: "IMAP SSL 端口", email: "收件邮箱账号", account_id: "账套 / 账号 ID", client_id: "Client ID", client_secret: "Client Secret", app_key: "App Key", app_secret: "App Secret", service_id: "Service ID", account_name: "账套名称", company_name: "公司名称", domain: "授权域名", outer_instance_id: "外部实例 ID", group_name: "集团名称", accounts: "账套映射（JSON 对象）" };
const secretFields = new Set(["password", "client_secret", "app_secret", "app_key"]);
const fileUrl = (file: ConfigFile) => `/files/${encodeURIComponent(file.skill)}/${file.path.split("/").map(encodeURIComponent).join("/")}`;
async function request<T>(path = "", options: RequestInit = {}): Promise<T> {
  const response = await fetch(getApiUrl(`/hub/finance-config${path}`), { ...options, headers: { Authorization: `Bearer ${getApiToken()}`, "Content-Type": "application/json" } });
  const value = await response.json();
  if (!response.ok) throw new Error(typeof value.detail === "string" ? value.detail : "配置操作失败");
  return value as T;
}
function encode(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}
function decode(value: string): string {
  return new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(atob(value), (c) => c.charCodeAt(0)));
}

export default function FinanceConfig() {
  const { message, modal } = App.useApp();
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [connection, setConnection] = useState<Connection | null>(null);
  const [form] = Form.useForm();
  const [skill, setSkill] = useState<string>();
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<ConfigFile | null>(null);
  const [text, setText] = useState("");
  const [upload, setUpload] = useState<string | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const load = useCallback(async () => {
    try { setData(await request<Data>()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : "加载失败"); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const skills = useMemo(() => Array.from(new Map((data?.files || []).map((file) => [file.skill, file.display_name]))).map(([value, label]) => ({ value, label })), [data]);
  const files = (data?.files || []).filter((file) => (!skill || file.skill === skill) && `${file.path} ${file.display_name}`.toLowerCase().includes(query.toLowerCase()));
  const isText = editing ? /\.(json|md|txt|csv|yaml|yml)$/i.test(editing.path) : false;
  async function saveConnection() {
    try {
      const draft = await form.validateFields();
      const values: Record<string, unknown> = {};
      for (const key of connection!.fields) if (draft[key]?.trim()) values[key] = key === "accounts" ? JSON.parse(draft[key]) : draft[key];
      setBusy(true);
      await request(`/connections/${connection!.id}`, { method: "PUT", body: JSON.stringify({ values, enabled: draft.enabled, revision: data!.revision }) });
      setConnection(null); form.resetFields(); await load(); message.success("已加密保存，空闲运行环境将在下次请求时应用");
    } catch (e) { if (e instanceof Error) message.error(e.message); }
    finally { setBusy(false); }
  }
  async function openFile(file: ConfigFile) {
    setFileLoading(true); setEditing(file); setUpload(null); setText("");
    try {
      if (/\.(json|md|txt|csv|yaml|yml)$/i.test(file.path)) {
        const value = await request<{ content: string }>(fileUrl(file)); setText(decode(value.content));
      }
    } catch (e) { message.error(e instanceof Error ? e.message : "文件读取失败"); setEditing(null); }
    finally { setFileLoading(false); }
  }
  async function saveFile() {
    if (!editing || !data) return;
    try {
      setBusy(true);
      const content = upload || (isText ? encode(text) : null);
      if (!content) throw new Error("请先选择模板文件");
      await request(fileUrl(editing), { method: "PUT", body: JSON.stringify({ content, revision: data.revision }) });
      setEditing(null); await load(); message.success("已保存共享配置，技能更新后仍会保留");
    } catch (e) { message.error(e instanceof Error ? e.message : "保存失败"); }
    finally { setBusy(false); }
  }
  async function apply() {
    setBusy(true);
    try {
      const value = await request<{ items: { pending: boolean; error?: string }[] }>("/apply", { method: "POST", body: "{}" });
      await load();
      if (value.items.some((item) => item.error)) message.error("部分运行环境应用失败，请查看运行环境状态");
      else if (value.items.some((item) => item.pending)) message.info("空闲环境已应用；运行中或已停止的环境将在下次空闲启动时应用");
      else message.success("所有运行环境已应用");
    } catch (e) { message.error(e instanceof Error ? e.message : "应用失败"); }
    finally { setBusy(false); }
  }
  if (!data) return error ? <Alert type="error" message={error} action={<Button onClick={load}>重试</Button>} /> : <Spin />;
  return <section className={styles.root}>
    <div className={styles.header}>
      <div><span className={styles.eyebrow}>共享配置</span><h1>财务配置中心</h1><p>一次配置，按已分配的技能复用。更新或重装技能不丢失配置。</p></div>
      <Space><Button icon={<RefreshCw size={15} />} onClick={load}>刷新</Button><Button type="primary" loading={busy} onClick={apply}>应用到空闲环境</Button></Space>
    </div>
    {error && <Alert type="error" message={error} showIcon />}
    <div className={styles.status}>
      <span>配置版本 {data.revision}</span>
      {data.runtimes.map((runtime) => <Tag key={runtime.id} color={runtime.pending ? "orange" : "green"}>{runtime.username} · {runtime.pending ? "待应用" : "已同步"}</Tag>)}
    </div>
    <Tabs items={[
      { key: "connections", label: <Space><Database size={15} />系统连接</Space>, children: <>
        <Alert type="info" showIcon message="仅管理员可维护。密码和密钥不回显，留空表示保留原值。" description="有相关技能权限的运行环境会获得对应连接；运行环境内的智能体可以使用这些凭据。智能体会通过工作区 FINANCE_CONFIG.md 找到配置文件并复用，缺少时才提示补齐。" />
        <div className={styles.grid}>{data.connections.map((item) => <Card key={item.id} className={styles.card}>
          <div className={styles.cardTitle}><h3>{item.title}</h3><Tag color={item.enabled ? "success" : "default"}>{item.enabled ? "已启用" : "未启用"}</Tag></div>
          <p className={styles.filename}>~/.config/finance/{item.filename}</p>
          <p>用于 {item.skills.length} 个技能 · 已配置 {item.configured_fields.length} 项</p>
          <Button onClick={() => { setConnection(item); form.resetFields(); form.setFieldsValue({ ...item.values, enabled: item.enabled }); }}>配置连接</Button>
        </Card>)}</div>
        <p className={styles.note}>启用前需要填写真实账号及授权。凭据可复用；验证码、登录失效及上游权限变化仍需按系统提示处理。任务当期材料仍在聊天中上传。</p>
      </> },
      { key: "files", label: <Space><FileSliders size={15} />业务规则与模板</Space>, children: <>
        <Alert type="info" showIcon message="共享覆盖对应技能的规则与模板，不修改技能仓库原文件。" description="选择已有文件编辑或替换。恢复默认会使用当前技能版本自带的文件；保存后对该技能的所有使用者生效。" />
        {data.unresolved_files.length > 0 && <Alert type="warning" message="部分已保存配置在当前技能版本中找不到对应文件，未自动应用" description={data.unresolved_files.join("、")} />}
        <div className={styles.filters}><Select allowClear showSearch optionFilterProp="label" placeholder="所有财务技能" options={skills} value={skill} onChange={setSkill} /><Input.Search allowClear placeholder="搜索规则或模板" value={query} onChange={(e) => setQuery(e.target.value)} /></div>
        <div className={styles.files}>{files.length ? files.map((file) => <div className={styles.fileRow} key={`${file.skill}/${file.path}`}>
          <div><strong>{file.display_name}</strong><div className={styles.filename}>{file.path}</div></div>
          <Space wrap><Tag color={file.customized ? "blue" : "default"}>{file.customized ? "共享配置" : "技能默认"}</Tag><span>{(file.size / 1024).toFixed(1)} KB</span><Button onClick={() => openFile(file)}>编辑 / 替换</Button>{file.customized && <Button type="text" onClick={() => modal.confirm({ title: "恢复技能默认配置？", content: `${file.display_name} · ${file.path}`, onOk: async () => { await request(fileUrl(file), { method: "DELETE", body: JSON.stringify({ revision: data.revision }) }); await load(); } })}>恢复默认</Button>}</Space>
        </div>) : <Empty description="没有匹配的规则或模板" />}</div>
      </> },
    ]} />
    <Modal title={connection?.title} open={!!connection} onCancel={() => { setConnection(null); form.resetFields(); }} onOk={saveConnection} confirmLoading={busy} okText="加密保存" cancelText="取消" width={640} destroyOnHidden>
      <Form form={form} layout="vertical" preserve={false}>
        <Alert type="info" showIcon message="网址、账号可直接修改；密钥留空保留原值。" description="保存并应用后，智能体按 FINANCE_CONFIG.md 中的路径读取配置。SMTP / IMAP 当前使用 SSL 连接。" style={{ marginBottom: 16 }} />
        <Form.Item name="enabled" label="启用连接" valuePropName="checked"><Switch /></Form.Item>
        {connection?.fields.map((field) => <Form.Item key={field} name={field} label={<span>{labels[field] || field} {connection.required.includes(field) && <span className={styles.required}>*</span>} {connection.configured_fields.includes(field) && <Tag>已保存</Tag>}</span>}>
          {field === "accounts" ? <Input.TextArea rows={7} placeholder={'{"公司简称":{"account_id":"账套 ID","app_key":"...","app_secret":"..."}}'} /> : secretFields.has(field) ? <Input.Password autoComplete="new-password" placeholder={connection.configured_fields.includes(field) ? "留空保留已保存的值" : "请输入"} /> : <Input autoComplete="off" placeholder={connection.configured_fields.includes(field) ? "留空保留已保存的值" : "请输入"} />}
        </Form.Item>)}
      </Form>
    </Modal>
    <Modal title={editing ? `${editing.display_name} · ${editing.path}` : "配置文件"} open={!!editing} width={860} onCancel={() => setEditing(null)} onOk={saveFile} okButtonProps={{ disabled: fileLoading }} confirmLoading={busy} okText="保存共享配置" cancelText="取消" destroyOnHidden>
      <Spin spinning={fileLoading}><Space direction="vertical" style={{ width: "100%" }}>
        <Upload accept={editing ? `.${editing.path.split(".").pop()}` : undefined} maxCount={1} fileList={[]} beforeUpload={async (file) => {
          try {
            if (file.size > 8 * 1024 * 1024) throw new Error("文件不能超过 8 MB");
            if (isText) { setText(await file.text()); setUpload(null); }
            else { const reader = new FileReader(); const content = await new Promise<string>((resolve, reject) => { reader.onload = () => resolve(String(reader.result).split(",")[1]); reader.onerror = reject; reader.readAsDataURL(file); }); setUpload(content); }
            message.success(`已选择 ${file.name}，点击保存后生效`);
          } catch (e) { message.error(e instanceof Error ? e.message : "读取文件失败"); }
          return false;
        }}><Button icon={<UploadIcon size={15} />}>选择替换文件</Button></Upload>
        {isText ? <Input.TextArea className={styles.editor} rows={18} value={text} onChange={(e) => { setText(e.target.value); setUpload(null); }} /> : <Alert type={upload ? "success" : "info"} message={upload ? "模板已选好，等待保存" : "上传新的模板以替换当前模板"} />}
      </Space></Spin>
    </Modal>
  </section>;
}
