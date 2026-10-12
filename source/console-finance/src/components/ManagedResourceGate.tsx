import { useEffect, useState, type ReactNode } from "react";
import { Alert, Empty, Spin } from "antd";
import { Navigate } from "react-router-dom";
import {
  ADMIN_RESOURCE_ROUTES,
  useHubResourceAccess,
} from "../hooks/useHubResourceAccess";
import { useAgentStore } from "../stores/agentStore";

export function ManagedResourceGate({
  routeId,
  children,
}: {
  routeId: string;
  children: ReactNode;
}) {
  const access = useHubResourceAccess();
  const agents = useAgentStore((state) => state.agents);
  const refreshAgents = useAgentStore((state) => state.refreshAgents);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (access.loading || !access.managed || routeId !== "core.chat") return;
    let active = true;
    const refresh = () =>
      refreshAgents()
        .then(() => {
          if (active) {
            setReady(true);
            setError("");
          }
        })
        .catch(() => {
          if (active) setError("无法加载已分配智能体，请刷新重试");
        });
    void refresh();
    const timer = window.setInterval(refresh, 15000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [access.loading, access.managed, routeId, refreshAgents]);
  if (access.loading)
    return <Spin style={{ display: "block", margin: "20vh auto" }} />;
  if (access.error || error)
    return <Alert type="error" showIcon message={access.error || error} />;
  if (access.managed && ADMIN_RESOURCE_ROUTES.has(routeId))
    return <Navigate to="/settings/general" replace />;
  if (access.managed && routeId === "core.chat") {
    if (!ready)
      return <Spin style={{ display: "block", margin: "20vh auto" }} />;
    if (
      !agents.some(
        (agent) => agent.enabled && agent.available_in_chat !== false,
      )
    )
      return (
        <div style={{ padding: "18vh 24px" }}>
          <Empty description="尚未分配智能体，请联系管理员。分配后即可在这里开始对话。" />
        </div>
      );
  }
  return children;
}

export function AdminModelControl({ children }: { children: ReactNode }) {
  const { managed, loading } = useHubResourceAccess();
  return managed || loading ? (
    <span style={{ fontSize: 12, opacity: 0.65 }}>管理员配置</span>
  ) : (
    children
  );
}
