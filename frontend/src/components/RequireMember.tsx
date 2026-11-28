import type { ReactNode } from "react";
import { canViewStrategy, isAdmin, useMe } from "../auth";
import { LoginButton } from "./LoginButton";

/** Shown in place of 策略一 content to anyone who cannot see it yet. */
export function MembersOnly({ what }: { what: string }) {
  const me = useMe();
  const user = me.data?.user;
  if (me.isLoading) return <div className="muted">載入中…</div>;
  if (user?.status === "pending") {
    return (
      <div className="card gate">
        <strong>已收到你的申請</strong>
        <div className="small secondary">管理員審核通過後就可以看{what}。審核好了重新整理頁面即可。</div>
      </div>
    );
  }
  return (
    <div className="card gate">
      <strong>登入後可以看{what}</strong>
      <div className="small secondary">用 Google 帳號登入；新帳號要等管理員審核通過才能使用。</div>
      <LoginButton size="large" />
    </div>
  );
}

/** Page wrapper: approved users see `children`, everyone else a sign-in / waiting card. */
export function RequireMember({ what, children }: { what: string; children: ReactNode }) {
  const me = useMe();
  if (me.isLoading) return <div className="page muted">載入中…</div>;
  if (!canViewStrategy(me.data?.user)) {
    return (
      <div className="page">
        <MembersOnly what={what} />
      </div>
    );
  }
  return <>{children}</>;
}

export function RequireAdmin({ children }: { children: ReactNode }) {
  const me = useMe();
  if (me.isLoading) return <div className="page muted">載入中…</div>;
  if (!isAdmin(me.data?.user)) {
    return (
      <div className="page">
        {me.data?.user ? <div className="card gate">只有管理員可以看這一頁。</div> : <MembersOnly what="這一頁" />}
      </div>
    );
  }
  return <>{children}</>;
}
