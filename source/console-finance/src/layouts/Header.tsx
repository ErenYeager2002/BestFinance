import { Layout, Space, Dropdown } from "antd";
import type { MenuProps } from "antd";
import { Button } from "@agentscope-ai/design";
import { InfoCircleOutlined } from "@ant-design/icons";
import { useTranslation } from "react-i18next";
import LanguageSwitcher, {
  LANGUAGE_LIST,
} from "../components/LanguageSwitcher/index";
import ThemeToggleButton from "../components/ThemeToggleButton";
import { useTheme } from "../contexts/ThemeContext";
import { Slot } from "../plugins/registry/Slot";
import AppBrand from "./AppBrand";
import styles from "./index.module.less";

const { Header: AntHeader } = Layout;

export default function Header({
  showBrand = false,
}: {
  showBrand?: boolean;
  hubMode?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { setThemeMode } = useTheme();

  const mobileMenuItems: MenuProps["items"] = [
    {
      key: "language",
      label: t("sidebar.settings.language"),
      children: LANGUAGE_LIST.map(({ key, label }) => ({
        key,
        label,
        onClick: () => {
          i18n.changeLanguage(key);
          localStorage.setItem("language", key);
        },
      })),
    },
    {
      key: "theme",
      label: t("sidebar.settings.theme"),
      children: [
        {
          key: "light",
          label: t("theme.light"),
          onClick: () => setThemeMode("light"),
        },
        {
          key: "dark",
          label: t("theme.dark"),
          onClick: () => setThemeMode("dark"),
        },
        {
          key: "system",
          label: t("theme.system"),
          onClick: () => setThemeMode("system"),
        },
      ],
    },
  ];

  return (
    <AntHeader className={styles.header}>
      <div className={styles.headerPluginLeft}>
        {showBrand && <AppBrand />}
        <Slot name="header.left" kind="fill" />
      </div>
      <Space size="middle">
        <Slot name="header.right" kind="fill" />
        <span className={styles.hideOnMobile}>
          <LanguageSwitcher />
        </span>
        <span className={styles.hideOnMobile}>
          <ThemeToggleButton />
        </span>
        <Dropdown menu={{ items: mobileMenuItems }} placement="bottomRight">
          <Button
            type="text"
            icon={<InfoCircleOutlined />}
            className={styles.showOnMobile}
            title={t("nav.settings")}
          />
        </Dropdown>
      </Space>
    </AntHeader>
  );
}
