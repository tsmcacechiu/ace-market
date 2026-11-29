/** Who is signed in (plan/auth/SKILL.md §5). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api, type User } from "./api";

/** Where to go back to after Google's redirect sign-in (saved by LoginButton). */
export const LOGIN_RETURN_KEY = "loginReturn";

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: 5 * 60_000, retry: 2 });
}

/** Approved users (and admins) may see 策略一. */
export const canViewStrategy = (user: User | null | undefined) => user?.status === "active";
export const isAdmin = (user: User | null | undefined) => canViewStrategy(user) && user?.role === "admin";

/**
 * After signing in or out every cached response may be wrong (策略一 data, `regime` on the
 * boards), so drop them all and let the pages on screen fetch again.
 */
export function useResetAfterAuth() {
  const qc = useQueryClient();
  return useCallback(() => qc.resetQueries(), [qc]);
}

export function useLogout() {
  const reset = useResetAfterAuth();
  return useCallback(async () => {
    await api.logout();
    await reset();
  }, [reset]);
}

const LOGIN_ERRORS: Record<string, string> = {
  invalid: "Google 登入驗證失敗，請再試一次。",
  disabled: "這個帳號已被停用，請聯絡管理員。",
  csrf: "登入請求驗證失敗，請重新整理頁面後再試一次。",
  not_configured: "網站尚未設定 Google 登入。",
};

/**
 * Google's redirect sign-in comes back to `/?login=ok` or `/?login_error=<why>` (set by
 * /api/auth/google/redirect). Return to the page the user signed in from, refresh everything
 * (策略一 data depends on who is signed in), and hand back an error message to show, if any.
 */
export function useLoginResult(): [string | null, () => void] {
  const location = useLocation();
  const navigate = useNavigate();
  const reset = useResetAfterAuth();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const ok = params.get("login");
    const why = params.get("login_error");
    if (!ok && !why) return;
    if (why) setError(LOGIN_ERRORS[why] ?? LOGIN_ERRORS.invalid);
    const back = sessionStorage.getItem(LOGIN_RETURN_KEY);
    sessionStorage.removeItem(LOGIN_RETURN_KEY);
    params.delete("login");
    params.delete("login_error");
    const rest = params.toString();
    const here = location.pathname + (rest ? `?${rest}` : "");
    navigate(back && back.startsWith("/") && !back.startsWith("//") ? back : here, { replace: true });
    if (ok) void reset();
  }, [location.pathname, location.search, navigate, reset]);

  return [error, () => setError(null)];
}
