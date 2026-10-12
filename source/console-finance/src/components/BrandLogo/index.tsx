import type { CSSProperties } from "react";
import { APP_NAME } from "../../constants/branding";
import styles from "./index.module.less";

interface BrandLogoProps {
  className?: string;
  style?: CSSProperties;
}

export default function BrandLogo({ className, style }: BrandLogoProps) {
  return (
    <span
      className={[styles.brandLogo, className].filter(Boolean).join(" ")}
      style={style}
      role="img"
      aria-label={APP_NAME}
    >
      <img src="/qwenpaw.png" alt="" aria-hidden="true" />
      <span aria-hidden="true">{APP_NAME}</span>
    </span>
  );
}
