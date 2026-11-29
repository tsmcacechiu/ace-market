import { useMutation, useQueryClient } from "@tanstack/react-query";
import { NavLink } from "react-router-dom";
import { api, BOARDS } from "../api";
import { canViewStrategy, isAdmin, useLoginResult, useLogout, useMe } from "../auth";
import { LoginButton } from "./LoginButton";

/** Top bar: the boards, 策略一 pages for approved users, and sign-in / account on the right. */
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

  return (
    <nav className="site-nav" aria-label="主選單">
      <div className="site-nav-inner">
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

        <div className="site-nav-account">
          {user ? (
            <>
              {user.picture ? (
                <img className="avatar" src={user.picture} alt="" referrerPolicy="no-referrer" />
              ) : null}
              <span className="small account-name" title={user.email}>
                {user.name ?? user.email}
              </span>
              {user.status === "pending" && <span className="status-tag status-pending">待審核</span>}
              {canViewStrategy(user) && (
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
              <button className="link-button small" onClick={() => void logout()}>
                登出
              </button>
            </>
          ) : (
            !me.isLoading && <LoginButton />
          )}
        </div>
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
