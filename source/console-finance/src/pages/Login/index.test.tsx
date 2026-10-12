import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { authApi } from "../../api/modules/auth";
import LoginPage from ".";

const navigate = vi.fn();
const changeLanguage = vi.fn();

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => key,
    i18n: {
      language: "en",
      resolvedLanguage: "en",
      changeLanguage,
    },
  }),
}));

vi.mock("react-router-dom", () => ({
  useNavigate: () => navigate,
  useSearchParams: () => [new URLSearchParams()],
}));

vi.mock("../../api/modules/auth", () => ({
  authApi: {
    getStatus: vi.fn(),
    login: vi.fn(),
    register: vi.fn(),
  },
}));

vi.mock("../../contexts/ThemeContext", () => ({
  useTheme: () => ({ isDark: false }),
}));

vi.mock("../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({
    message: {
      error: vi.fn(),
      info: vi.fn(),
      success: vi.fn(),
    },
  }),
}));

describe("LoginPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it("logs into Hub directly without a terms confirmation", async () => {
    vi.mocked(authApi.getStatus).mockResolvedValue({
      enabled: true,
      has_users: true,
      mode: "hub",
    });
    vi.mocked(authApi.login).mockResolvedValue({
      token: "hub-token",
      username: "ray",
    });

    render(<LoginPage />);

    const languageSwitcher = await screen.findByRole("button", {
      name: "login.switchLanguage",
    });
    expect(languageSwitcher).toHaveTextContent("简体中文");
    fireEvent.click(languageSwitcher);
    expect(changeLanguage).toHaveBeenCalledWith("zh");
    expect(localStorage.getItem("language")).toBe("zh");

    fireEvent.change(screen.getByPlaceholderText("login.usernamePlaceholder"), {
      target: { value: "ray" },
    });
    fireEvent.change(screen.getByPlaceholderText("login.passwordPlaceholder"), {
      target: { value: "password" },
    });
    fireEvent.click(screen.getByRole("button", { name: "login.submit" }));

    await waitFor(() =>
      expect(authApi.login).toHaveBeenCalledWith("ray", "password"),
    );
    expect(localStorage.getItem("qwenpaw_auth_token")).toBe("hub-token");
    expect(navigate).toHaveBeenCalledWith("/chat", { replace: true });
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.queryByText("login.hubDisclaimerTitle"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "login.hubTerms" }),
    ).not.toBeInTheDocument();
  });

  it("does not change the standard app login", async () => {
    vi.mocked(authApi.getStatus).mockResolvedValue({
      enabled: true,
      has_users: true,
    });

    render(<LoginPage />);

    await waitFor(() => expect(authApi.getStatus).toHaveBeenCalledOnce());
    expect(
      screen.queryByText("login.hubDisclaimerTitle"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "login.switchLanguage" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "login.submit" })).toBeEnabled();
  });
});
