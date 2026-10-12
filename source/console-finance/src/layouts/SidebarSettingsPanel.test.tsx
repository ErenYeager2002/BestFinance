import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { renderWithProviders } from "../test/common_setup";
import SidebarSettingsPanel from "./SidebarSettingsPanel";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, fallback?: string) => fallback ?? key,
    i18n: { language: "en", changeLanguage: vi.fn() },
  }),
}));
vi.mock("../contexts/ThemeContext", () => ({
  useTheme: () => ({ themeMode: "light", setThemeMode: vi.fn() }),
}));

describe("BestFinance quick menu", () => {
  it("opens local platform information without upstream navigation", () => {
    const onOpenAbout = vi.fn();
    const onClose = vi.fn();
    renderWithProviders(
      <SidebarSettingsPanel
        version="2.2.1"
        onOpenAbout={onOpenAbout}
        onClose={onClose}
        onOpenDesktopMode={vi.fn()}
        onOpenSettings={vi.fn()}
      />,
    );
    for (const name of ["Tutorial", "Changelog", "FAQ"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: /About BestFinance/ }));
    expect(onOpenAbout).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "Settings" })).toBeVisible();
  });
});
