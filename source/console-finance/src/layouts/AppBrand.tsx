import { message } from "antd";
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { invoke } from "@tauri-apps/api/core";
import api from "../api";
import BrandLogo from "../components/BrandLogo";
import { Slot } from "../plugins/registry/Slot";
import { isDesktopApp } from "../tauri/backendRuntime";
import styles from "./index.module.less";

interface AppBrandProps {
  action?: ReactNode;
  hidden?: boolean;
  version?: string;
}

export default function AppBrand({
  action,
  hidden = false,
  version: versionProp,
}: AppBrandProps) {
  const [loadedVersion, setLoadedVersion] = useState("");
  const version = versionProp ?? loadedVersion;
  const logoClicksRef = useRef<number[]>([]);

  useEffect(() => {
    if (versionProp !== undefined) return;
    void api
      .getVersion()
      .then((response) => setLoadedVersion(response?.version ?? ""))
      .catch(() => {});
  }, [versionProp]);

  const handleLogoClick = () => {
    if (!isDesktopApp()) return;
    const now = Date.now();
    logoClicksRef.current = logoClicksRef.current.filter(
      (time) => time > now - 3000,
    );
    logoClicksRef.current.push(now);
    if (logoClicksRef.current.length < 8) return;

    logoClicksRef.current = [];
    void invoke("open_devtools")
      .then(() => message.success("DevTools opened"))
      .catch((error: unknown) => {
        const detail = error instanceof Error ? error.message : String(error);
        console.error("Failed to open DevTools:", detail);
        message.error(`DevTools error: ${detail}`);
      });
  };

  return (
    <div className={styles.appBrand} hidden={hidden}>
      <span className={styles.appBrandLogo} onClick={handleLogoClick}>
        <Slot name="header.logo" kind="replace">
          <BrandLogo className={styles.logoImg} />
        </Slot>
      </span>
      <span className={styles.logoDivider} />
      <span className={styles.appBrandVersionArea}>
        {version && <span className={styles.versionBadge}>v{version}</span>}
      </span>
      {action && <span className={styles.appBrandAction}>{action}</span>}
    </div>
  );
}
