import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Spin,
  Tabs,
  Tag,
} from "antd";
import { Bot, Search, Sparkles } from "lucide-react";
import { getApiToken, getApiUrl } from "../../api/config";
import type { HubUser } from "../../api/modules/hub";
import styles from "./resources.module.less";

const AgentsPage = lazy(() => import("../Settings/Agents"));
const SkillPoolPage = lazy(() => import("../Settings/SkillPool"));
type Kind = "agents" | "skills";
type Item = {
  id: string;
  name: string;
  display_name?: string;
  description: string;
  owner: string;
  available?: boolean;
  backend?: string;
  version?: string;
};
type Assignment = { agents: string[]; skills: string[]; revision: number };
type Data = {
  administrator: boolean;
  assignment: Assignment;
  catalog: Record<Kind, Item[]>;
};

async function resourcesRequest<T>(
  userId: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(
    getApiUrl(`/hub/admin/users/${encodeURIComponent(userId)}/resources`),
    {
      ...options,
      headers: {
        Authorization: `Bearer ${getApiToken()}`,
        "Content-Type": "application/json",
      },
    },
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string" ? data.detail : "保存失败，请刷新后重试",
    );
  return data as T;
}

export default function ResourceManagement({
  user,
  kind,
  onClose,
}: {
  user: HubUser;
  kind: Kind;
  onClose: () => void;
}) {
  const { message } = App.useApp();
  const [data, setData] = useState<Data | null>(null);
  const [draft, setDraft] = useState<Assignment>({
    agents: [],
    skills: [],
    revision: 0,
  });
  const [tab, setTab] = useState(user.role === "admin" ? "manage" : "assign");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const title = kind === "agents" ? "智能体管理" : "Skill 管理";
  const Icon = kind === "agents" ? Bot : Sparkles;
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const result = await resourcesRequest<Data>(user.user_id);
      setData(result);
      setDraft(result.assignment);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoading(false);
    }
  }, [user.user_id]);
  useEffect(() => {
    void load();
  }, [load]);
  const save = async () => {
    setSaving(true);
    setError("");
    try {
      await resourcesRequest(user.user_id, {
        method: "PUT",
        body: JSON.stringify(draft),
      });
      message.success("分配已生效");
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const items = (data?.catalog[kind] ?? []).filter((item) =>
    `${item.display_name || ""} ${item.name} ${item.description} ${item.owner}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  const missing = draft[kind].filter(
    (key) => !data?.catalog[kind].some((item) => item.id === key),
  );
  return (
    <Modal
      open
      width={920}
      centered
      onCancel={saving ? undefined : onClose}
      maskClosable={!saving}
      title={
        <div className={styles.title}>
          <span className={styles.icon}>
            <Icon size={20} />
          </span>
          <div>
            {title}
            <small>
              {user.username} ·{" "}
              {user.role === "admin" ? "管理员资源" : "按用户分配"}
            </small>
          </div>
        </div>
      }
      footer={
        tab === "assign" && !data?.administrator ? (
          <div className={styles.footer}>
            <span>已选 {draft[kind].length} 项</span>
            <Button onClick={onClose} disabled={saving}>
              取消
            </Button>
            <Button
              type="primary"
              loading={saving}
              disabled={loading || !data}
              onClick={save}
            >
              保存分配
            </Button>
          </div>
        ) : (
          <Button onClick={onClose}>完成</Button>
        )
      }
    >
      <Tabs
        activeKey={tab}
        onChange={(key) => {
          setTab(key);
          if (key === "assign") void load();
        }}
        items={[
          ...(!data?.administrator && user.role !== "admin"
            ? [{ key: "assign", label: "分配给此用户" }]
            : []),
          {
            key: "manage",
            label: kind === "agents" ? "创建与维护智能体" : "导入与更新 Skill",
          },
        ]}
      />
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          style={{ marginBottom: 16 }}
          action={
            <Button size="small" onClick={load}>
              刷新
            </Button>
          }
        />
      )}
      <div className={styles.body}>
        {tab === "manage" ? (
          <>
            <p className={styles.hint}>
              以下为当前管理员的统一资源。维护后返回分配页，选择此用户可以使用的项目。
            </p>
            <Suspense fallback={<Spin />}>
              {kind === "agents" ? <AgentsPage /> : <SkillPoolPage />}
            </Suspense>
          </>
        ) : loading ? (
          <div className={styles.loading}>
            <Spin />
          </div>
        ) : (
          <>
            <p className={styles.hint}>
              {kind === "agents"
                ? "用户直接使用管理员配置与登录授权，聊天和文件保持独立。取消选择即可撤销使用权限。"
                : "选中的 Skill 将提供给此用户已分配的智能体，用户无需自行导入或配置。"}
            </p>
            <Input
              allowClear
              prefix={<Search size={15} />}
              placeholder={kind === "agents" ? "搜索智能体" : "搜索 Skill"}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            {missing.length > 0 && (
              <Alert
                type="warning"
                message={`${missing.length} 项资源已移除，保存前请清除失效项。`}
                action={
                  <Button
                    size="small"
                    onClick={() =>
                      setDraft({
                        ...draft,
                        [kind]: draft[kind].filter(
                          (key) => !missing.includes(key),
                        ),
                      })
                    }
                  >
                    清除失效项
                  </Button>
                }
              />
            )}
            <div className={styles.grid}>
              {items.map((item) => {
                const checked = draft[kind].includes(item.id);
                const disabled =
                  kind === "agents" && item.available === false && !checked;
                return (
                  <label
                    key={item.id}
                    className={`${styles.card} ${
                      checked ? styles.selected : ""
                    } ${disabled ? styles.disabled : ""}`}
                  >
                    <Checkbox
                      checked={checked}
                      disabled={disabled || saving}
                      onChange={(event) =>
                        setDraft((previous) => ({
                          ...previous,
                          [kind]: event.target.checked
                            ? [...previous[kind], item.id]
                            : previous[kind].filter((key) => key !== item.id),
                        }))
                      }
                    />
                    <div>
                      <strong>{item.display_name || item.name}</strong>
                      <p>
                        {item.description ||
                          (kind === "agents"
                            ? "由管理员统一配置"
                            : "管理员维护的工作技能")}
                      </p>
                      <span>
                        {item.owner}
                        {item.backend ? ` · ${item.backend}` : ""}
                        {item.version ? ` · ${item.version}` : ""}
                      </span>
                      {disabled && <Tag>未启用</Tag>}
                    </div>
                  </label>
                );
              })}
            </div>
            {items.length === 0 && (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={
                  query
                    ? "没有匹配的资源"
                    : "还没有可分配资源，请先在维护页创建或导入"
                }
              />
            )}
          </>
        )}
      </div>
    </Modal>
  );
}
