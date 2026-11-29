import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useMe, useResetAfterAuth } from "../auth";

/** Minimal typing for Google Identity Services (https://accounts.google.com/gsi/client). */
type Gsi = {
  accounts: {
    id: {
      initialize(opts: { client_id: string; callback: (r: { credential: string }) => void }): void;
      renderButton(el: HTMLElement, opts: Record<string, string | number>): void;
    };
  };
};
declare global {
  interface Window {
    google?: Gsi;
  }
}

let gsiLoad: Promise<Gsi> | null = null;
function loadGsi(): Promise<Gsi> {
  gsiLoad ??= new Promise<Gsi>((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "https://accounts.google.com/gsi/client";
    s.async = true;
    s.onload = () => (window.google ? resolve(window.google) : reject(new Error("Google 登入載入失敗")));
    s.onerror = () => {
      gsiLoad = null; // allow a retry on the next render
      reject(new Error("Google 登入載入失敗"));
    };
    document.head.appendChild(s);
  });
  return gsiLoad;
}

// One handler for every button on the page (initialize keeps only the last callback).
let onCredential: (credential: string) => void = () => {};
let initializedFor: string | null = null;

/** "Sign in with Google". The first person ever to sign in becomes admin. */
export function LoginButton({ size = "medium" }: { size?: "medium" | "large" }) {
  const me = useMe();
  const reset = useResetAfterAuth();
  const ref = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const clientId = me.data?.google_client_id ?? null;

  useEffect(() => {
    if (!clientId || !ref.current) return;
    let cancelled = false;
    loadGsi()
      .then((g) => {
        if (cancelled || !ref.current) return;
        onCredential = (credential) => {
          api
            .loginWithGoogle(credential)
            .then(() => reset())
            .catch((e) =>
              setError(
                e instanceof ApiError && e.status === 403 ? "這個帳號已被停用，請聯絡管理員。" : `登入失敗：${String(e)}`,
              ),
            );
        };
        if (initializedFor !== clientId) {
          g.accounts.id.initialize({ client_id: clientId, callback: (r) => onCredential(r.credential) });
          initializedFor = clientId;
        }
        g.accounts.id.renderButton(ref.current, { theme: "outline", size, text: "signin_with", locale: "zh-TW" });
      })
      .catch((e) => !cancelled && setError(String(e.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [clientId, size, reset]);

  if (me.isLoading) return null;
  if (!clientId) return <span className="small muted">登入未設定</span>;
  return (
    <span className="login-button">
      <div ref={ref} />
      {error && <span className="small error-text">{error}</span>}
    </span>
  );
}
