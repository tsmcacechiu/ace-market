import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, type AdminUser, type Role, type UserStatus } from "../api";
import { useMe } from "../auth";
import { formatDateTime } from "../format";

const STATUS: Record<UserStatus, { label: string; cls: string }> = {
  active: { label: "啟用", cls: "status-active" },
  pending: { label: "待審核", cls: "status-pending" },
  disabled: { label: "停用", cls: "status-disabled" },
};

const TABS = [
  ["all", "全部"],
  ["pending", "待審核"],
  ["active", "啟用"],
  ["disabled", "停用"],
] as const;

type Change = { status?: "active" | "disabled"; role?: Role };

const ERRORS: Record<string, string> = {
  "you cannot demote or disable yourself": "不能停用或降級自己。",
  "the last admin cannot be removed": "至少要留一個管理員。",
};

const when = (iso: string | null) => (iso ? formatDateTime(iso) : <span className="muted">–</span>);

/** 使用者管理 (plan/auth/SKILL.md §5): everyone who signed in, their state, and approval. */
export function AdminUsersPage() {
  const me = useMe().data?.user;
  const qc = useQueryClient();
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("all");
  const [error, setError] = useState<string | null>(null);
  const { data, isLoading, error: loadError } = useQuery({ queryKey: ["adminUsers"], queryFn: api.adminUsers });

  const update = useMutation({
    mutationFn: ({ id, change }: { id: number; change: Change }) => api.updateUser(id, change),
    onSuccess: () => {
      setError(null);
      return qc.invalidateQueries({ queryKey: ["adminUsers"] });
    },
    onError: (e) => setError(e instanceof ApiError ? (ERRORS[e.detail] ?? e.detail) : String(e)),
  });

  const users = data?.users ?? [];
  const byId = new Map(users.map((u) => [u.id, u]));
  const count = (s: UserStatus) => users.filter((u) => u.status === s).length;
  const shown = tab === "all" ? users : users.filter((u) => u.status === tab);

  const act = (u: AdminUser, change: Change, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    update.mutate({ id: u.id, change });
  };

  const actions = (u: AdminUser) => {
    const self = u.id === me?.id;
    const who = u.name ?? u.email;
    const busy = update.isPending;
    if (u.status === "pending") {
      return (
        <>
          <button disabled={busy} onClick={() => act(u, { status: "active" })}>
            核准
          </button>
          <button disabled={busy} onClick={() => act(u, { status: "disabled" }, `拒絕 ${who}？之後還可以重新啟用。`)}>
            拒絕
          </button>
        </>
      );
    }
    if (u.status === "disabled") {
      return (
        <button disabled={busy} onClick={() => act(u, { status: "active" })}>
          重新啟用
        </button>
      );
    }
    if (self) return <span className="small muted">（你）</span>;
    return (
      <>
        <button disabled={busy} onClick={() => act(u, { status: "disabled" }, `停用 ${who}？他會立刻被登出。`)}>
          停用
        </button>
        {u.role === "admin" ? (
          <button disabled={busy} onClick={() => act(u, { role: "member" }, `把 ${who} 降成一般會員？`)}>
            降為會員
          </button>
        ) : (
          <button disabled={busy} onClick={() => act(u, { role: "admin" }, `把 ${who} 升為管理員？他也能審核其他人。`)}>
            升為管理員
          </button>
        )}
      </>
    );
  };

  return (
    <div className="page">
      <header className="header">
        <h1>使用者管理</h1>
        {data && (
          <div className="small secondary">
            共 {users.length} 人：待審核 {count("pending")}、啟用 {count("active")}、停用 {count("disabled")}
          </div>
        )}
      </header>

      <div className="toolbar">
        <div className="seg" role="group" aria-label="狀態">
          {TABS.map(([key, label]) => (
            <button key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>
              {label}
              {key !== "all" && data ? ` ${count(key)}` : ""}
            </button>
          ))}
        </div>
      </div>

      {isLoading && <div className="muted">載入中…</div>}
      {loadError && <div className="card error">{String(loadError)}</div>}
      {error && <div className="card error">{error}</div>}

      {data && (
        <section className="card">
          {shown.length === 0 ? (
            <div className="muted">沒有{tab === "all" ? "" : STATUS[tab].label}的使用者</div>
          ) : (
            <div className="table-scroll">
              <table className="bt users">
                <thead>
                  <tr>
                    <th>名字</th>
                    <th>Gmail</th>
                    <th>狀態</th>
                    <th>角色</th>
                    <th>Email 通知</th>
                    <th>申請時間</th>
                    <th>最後登入</th>
                    <th>審核</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((u) => {
                    const reviewer = u.reviewed_by == null ? null : byId.get(u.reviewed_by);
                    return (
                      <tr key={u.id}>
                        <td>
                          <span className="user-cell">
                            {u.picture ? (
                              <img className="avatar" src={u.picture} alt="" referrerPolicy="no-referrer" />
                            ) : (
                              <span className="avatar avatar-empty" />
                            )}
                            {u.name ?? <span className="muted">（沒有名字）</span>}
                            {u.id === me?.id && <span className="small muted">（你）</span>}
                          </span>
                        </td>
                        <td>{u.email}</td>
                        <td>
                          <span className={`status-tag ${STATUS[u.status].cls}`}>{STATUS[u.status].label}</span>
                        </td>
                        <td>{u.role === "admin" ? "管理員" : "會員"}</td>
                        <td>{u.email_alerts ? "開" : <span className="muted">關</span>}</td>
                        <td>{when(u.created_at)}</td>
                        <td>{when(u.last_login_at)}</td>
                        <td className="small">
                          {u.reviewed_at ? (
                            <>
                              {reviewer ? (reviewer.name ?? reviewer.email) : `#${u.reviewed_by}`}
                              <div className="muted">{formatDateTime(u.reviewed_at)}</div>
                            </>
                          ) : (
                            <span className="muted">–</span>
                          )}
                        </td>
                        <td>
                          <span className="row-actions">{actions(u)}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
