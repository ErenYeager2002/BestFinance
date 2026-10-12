import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { renderWithProviders } from "@/test/common_setup";
import Header from "./Header";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: { language: "en", changeLanguage: vi.fn() },
  }),
}));

vi.mock("../contexts/ThemeContext", () => ({
  useTheme: () => ({ setThemeMode: vi.fn() }),
}));

vi.mock("../plugins/registry/Slot", () => ({ Slot: () => null }));

vi.mock("../components/LanguageSwitcher/index", () => ({
  default: () => <button>Language</button>,
  LANGUAGE_LIST: [{ key: "en", label: "English" }],
}));

vi.mock("../components/ThemeToggleButton", () => ({
  default: () => <button>Theme</button>,
}));

describe("Header project links", () => {
  it("removes project links in Hub while keeping language and theme controls", () => {
    renderWithProviders(<Header hubMode />);

    expect(screen.queryByText("header.resources")).not.toBeInTheDocument();
    expect(screen.queryByText("header.github")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Language" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Theme" })).toBeInTheDocument();
  });

  it("also removes upstream navigation in the personal workbench", () => {
    renderWithProviders(<Header />);

    expect(screen.queryByText("header.resources")).not.toBeInTheDocument();
    expect(screen.queryByText("header.github")).not.toBeInTheDocument();
  });

  it.each([true, false])(
    "keeps mobile preferences without upstream links (hubMode=%s)",
    async (hubMode) => {
      renderWithProviders(<Header hubMode={hubMode} />);
      fireEvent.mouseEnter(screen.getByTitle("nav.settings"));

      const menu = within(await screen.findByRole("menu"));
      expect(menu.getByText("sidebar.settings.language")).toBeInTheDocument();
      expect(menu.getByText("sidebar.settings.theme")).toBeInTheDocument();
      for (const key of [
        "header.tutorial",
        "header.featureDemos",
        "header.changelog",
        "header.faq",
        "header.github",
      ]) {
        expect(menu.queryByText(key)).not.toBeInTheDocument();
      }

      fireEvent.mouseEnter(menu.getByText("sidebar.settings.theme"));
      expect(await screen.findByText("theme.dark")).toBeInTheDocument();
    },
  );
});
