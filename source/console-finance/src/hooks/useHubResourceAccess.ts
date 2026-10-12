import { useEffect, useState } from "react";
import { getApiToken, getApiUrl } from "../api/config";

type Access = { managed: boolean; loading: boolean; error: string };
let cachedToken = "";
let pending: Promise<boolean> | null = null;

export const ADMIN_RESOURCE_ROUTES = new Set([
  "core.agents",
  "core.models",
  "core.skills",
  "core.skill-pool",
  "core.acp",
  "core.agent-config",
  "core.environments",
  "core.backups",
  "core.security",
]);
export const ADMIN_RESOURCE_SETTINGS = new Set([
  "agents",
  "models",
  "agent-skills",
  "skill-pool",
  "acp",
  "agent-config",
  "environments",
  "backups",
  "security",
]);

export function useHubResourceAccess(): Access {
  const [access, setAccess] = useState<Access>({
    managed: true,
    loading: true,
    error: "",
  });
  useEffect(() => {
    let active = true;
    const token = getApiToken();
    if (!pending || cachedToken !== token) {
      cachedToken = token;
      pending = fetch(getApiUrl("/hub/me/resources"), {
        headers: { Authorization: `Bearer ${token}` },
      })
        .then(async (response) => {
          if (response.status === 404) return false; // Standalone application.
          if (!response.ok) throw new Error("无法读取资源权限，请刷新重试");
          return Boolean((await response.json()).managed);
        })
        .catch((error) => {
          pending = null;
          throw error;
        });
    }
    pending
      .then((managed) => {
        if (active) setAccess({ managed, loading: false, error: "" });
      })
      .catch((error: Error) => {
        if (active)
          setAccess({ managed: true, loading: false, error: error.message });
      });
    return () => {
      active = false;
    };
  }, []);
  return access;
}
