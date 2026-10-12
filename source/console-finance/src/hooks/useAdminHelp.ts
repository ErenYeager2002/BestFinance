import { useEffect, useState } from "react";
import { authApi } from "../api/modules/auth";
import { hubApi } from "../api/modules/hub";

/** Configuration help links are available only to verified Hub admins. */
export function useAdminHelp() {
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    let active = true;
    void authApi
      .getStatus()
      .then(async (status) => {
        if (status.mode !== "hub") return;
        const user = await hubApi.me();
        if (active) setAllowed(user.role === "admin" && !user.disabled);
      })
      .catch(() => {
        if (active) setAllowed(false);
      });
    return () => {
      active = false;
    };
  }, []);
  return allowed;
}
