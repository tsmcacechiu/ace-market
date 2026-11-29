import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { LOGIN_RETURN_KEY, useMe } from "../auth";

/** Minimal typing for Google Identity Services (https://accounts.google.com/gsi/client). */
type Gsi = {
  accounts: {
    id: {
      initialize(opts: { client_id: string; ux_mode: "redirect"; login_uri: string }): void;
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

let initializedFor: string | null = null;

/**
 * "Sign in with Google", redirect mode: the whole page goes to Google and Google posts the ID
 * token to /api/auth/google/redirect, which sets the session cookie and sends the browser back.
 * No popup, so nothing depends on the popup messaging this page (blocked by some browsers'
 * Cross-Origin-Opener-Policy handling). The first person ever to sign in becomes admin.
 */
export function LoginButton({ size = "medium" }: { size?: "medium" | "large" }) {
  const me = useMe();
  const ref = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const clientId = me.data?.google_client_id ?? null;
  const location = useLocation();

  // Remember the page the button is on, so the user lands back here after Google's redirect.
  useEffect(() => {
    // Not the landing URL Google sends us back to: useLoginResult reads the saved page there.
    if (/[?&]login(_error)?=/.test(location.search)) return;
    sessionStorage.setItem(LOGIN_RETURN_KEY, location.pathname + location.search);
  }, [location.pathname, location.search]);

  useEffect(() => {
    if (!clientId || !ref.current) return;
    let cancelled = false;
    loadGsi()
      .then((g) => {
        if (cancelled || !ref.current) return;
        if (initializedFor !== clientId) {
          g.accounts.id.initialize({
            client_id: clientId,
            ux_mode: "redirect",
            login_uri: `${window.location.origin}/api/auth/google/redirect`,
          });
          initializedFor = clientId;
        }
        g.accounts.id.renderButton(ref.current, { theme: "outline", size, text: "signin_with", locale: "zh-TW" });
      })
      .catch((e) => !cancelled && setError(String(e.message ?? e)));
    return () => {
      cancelled = true;
    };
  }, [clientId, size]);

  if (me.isLoading) return null;
  if (!clientId) return <span className="small muted">登入未設定</span>;
  return (
    <span className="login-button">
      <div ref={ref} />
      {error && <span className="small error-text">{error}</span>}
    </span>
  );
}
