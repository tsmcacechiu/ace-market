import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { api, BOARDS } from "../api";
import { canViewStrategy, isAdmin, useLoginResult, useLogout, useMe } from "../auth";
import { LoginButton } from "./LoginButton";

/**
 * Top bar: the boards, 策略一 pages for approved users, and sign-in / account on the right.
 * On narrow screens the links and account controls fold into a hamburger menu.
 */
export function SiteNav() {
  const me = useMe();
  const logout = useLogout();
  const [loginError, clearLoginError] = useLoginResult();
  const user = me.data?.user ?? null;
  const qc = useQueryClient();
  const setEmail = useMutation({
    mutationFn: (on: boolean) => api.updateMe({ email_alerts: on }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["me"] }),
  });
  const [open, setOpen] = useState(false);
  const location = useLocation();

  // Close the menu after navigating, and on Escape.
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <nav className="site-nav" aria-label="主選單">
      <div className="site-nav-inner">
        <button
          type="button"
          className="site-nav-toggle"
          aria-expanded={open}
          aria-controls="site-nav-menu"
          aria-label={open ? "關閉選單" : "開啟選單"}
          onClick={() => setOpen((o) => !o)}
        >
          <span className="site-nav-toggle-icon" aria-hidden="true">
            {open ? "✕" : "☰"}
          </span>
          選單
        </button>

        <div id="site-nav-menu" className={open ? "site-nav-menu open" : "site-nav-menu"}>
          <div className="site-nav-links">
            {Object.values(BOARDS).map((b) => (
              <NavLink key={b.path} to={b.path} end className="site-nav-link">
                {b.title}
              </NavLink>
            ))}
            {canViewStrategy(user) && (
              <>
                <NavLink to="/strategy" className="site-nav-link">
                  策略總覽
                </NavLink>
                <NavLink to="/signals" className="site-nav-link">
                  訊號紀錄
                </NavLink>
              </>
            )}
            {isAdmin(user) && (
              <NavLink to="/admin/users" className="site-nav-link">
                使用者管理
              </NavLink>
            )}
          </div>

          {canViewStrategy(user) && (
            <div className="site-nav-account">
              {user && (
                <label className="toggle" title="策略一出現新提示時寄信到你的 Gmail">
                  <input
                    type="checkbox"
                    checked={user.email_alerts}
                    disabled={setEmail.isPending}
                    onChange={(e) => setEmail.mutate(e.target.checked)}
                  />
                  Email 通知
                </label>
              )}
            </div>
          )}
        </div>

        {/* Who is signed in, and sign in / out, stay on the bar, outside the collapsible menu, so it is always one tap
            away (and Google's button must render while visible). */}
        {(user || !me.isLoading) && (
          <div className="site-nav-login">
            {user ? (
              <>
                <span className="account-id">
                  {user.picture ? (
                    <img className="avatar" src={user.picture} alt="" referrerPolicy="no-referrer" />
                  ) : null}
                  <span className="small account-name" title={user.email}>
                    {user.name ?? user.email}
                  </span>
                  {user.status === "pending" && <span className="status-tag status-pending">待審核</span>}
                </span>
                <button className="link-button small" onClick={() => void logout()}>
                  登出
                </button>
              </>
            ) : (
              <LoginButton />
            )}
          </div>
        )}
      </div>
      {loginError && (
        <div className="login-error" role="alert">
          {loginError}
          <button className="link-button small" onClick={clearLoginError}>
            關閉
          </button>
        </div>
      )}
    </nav>
  );
}
