import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import { LEVEL_ICON } from "../components/AlertList";
import { COMPACT_QUERY, useMediaQuery } from "../hooks/useMediaQuery";

const HORIZONS = [
  ["1m", "1 個月"],
  ["3m", "3 個月"],
  ["6m", "6 個月"],
  ["12m", "12 個月"],
] as const;

const ret = (v: number | null) =>
  v === null ? <span className="muted">還沒到</span> : <span className={v >= 0 ? "chg-up" : "chg-down"}>{v > 0 ? "+" : ""}{v.toFixed(1)}%</span>;

type Signal = Awaited<ReturnType<typeof api.signals>>["signals"][number];

const price = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 2 });

function Backtest({ s }: { s: Signal }) {
  if (!s.backtest) return <span className="muted">–</span>;
  const b = s.backtest;
  return (
    <>
      {b.win_pct_12m?.toFixed(0)}% · {b.median_12m !== null && b.median_12m > 0 ? "+" : ""}
      {b.median_12m?.toFixed(1)}%
      <span className="bt-sub">
        {b.pooled ? `${b.group}合計 · ` : ""}n={b.n}
      </span>
    </>
  );
}

/** Phone layout: one card per signal, the four horizons in a small grid. */
function SignalList({ signals }: { signals: Signal[] }) {
  return (
    <ul className="state-list">
      {signals.map((s) => (
        <li key={`${s.target}-${s.date}-${s.kind}`}>
          <Link to={`/index/${s.target}`} className="state-list-row">
            <span className="state-list-head">
              <span className="state-list-name">{s.name}</span>
              <span className="small muted">{s.date}</span>
            </span>
            <span className="state-list-alert">
              {LEVEL_ICON[s.level]} {s.title}
              {s.sent ? <span className="muted"> · 已推播</span> : null}
            </span>
            <span className="state-list-meta">當天收盤 {price(s.price)}</span>
            <span className="signal-returns">
              {HORIZONS.map(([k, label]) => (
                <span key={k} className="signal-return">
                  <span className="signal-return-label">{label}後</span>
                  {ret(s.returns[k])}
                </span>
              ))}
            </span>
            <span className="state-list-meta">
              回測 12 個月上漲：<Backtest s={s} />
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** 訊號紀錄 (SKILL.md §9.6): real alerts and what happened after, next to the backtest. */
export function SignalsPage() {
  const [all, setAll] = useState(false);
  const { data, error, isLoading } = useQuery({
    queryKey: ["signals", all],
    queryFn: () => api.signals(all ? "all" : "action"),
  });
  const compact = useMediaQuery(COMPACT_QUERY);

  return (
    <div className="page">
      <header className="header">
        <h1>訊號紀錄</h1>
        <label className="toggle">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
          也顯示 🟡 快觸發
        </label>
      </header>
      <p className="small secondary">
        每天資料更新後發出的策略一提示，以及之後實際的漲跌，跟回測的數字放在一起比。累積一段時間後，就能看出回測在真實情況下準不準。
      </p>
      {isLoading && <div className="muted">載入中…</div>}
      {error && <div className="card error">{String(error)}</div>}
      {data && (
        <section className="card">
          {data.signals.length === 0 ? (
            <p className="muted">還沒有紀錄。每天資料更新後，只要有提示就會記在這裡。</p>
          ) : compact ? (
            <SignalList signals={data.signals} />
          ) : (
            <div className="table-scroll">
              <table className="bt">
                <thead>
                  <tr>
                    <th>日期 · 標的 · 提示</th>
                    <th>當天收盤</th>
                    {HORIZONS.map(([k, label]) => (
                      <th key={k}>{label}後</th>
                    ))}
                    <th>回測：12 個月上漲</th>
                  </tr>
                </thead>
                <tbody>
                  {data.signals.map((s) => (
                    <tr key={`${s.target}-${s.date}-${s.kind}`}>
                      <td>
                        {s.date} · <Link to={`/index/${s.target}`}>{s.name}</Link>
                        <span className="bt-sub">
                          {LEVEL_ICON[s.level]} {s.title}
                          {s.sent ? " · 已推播" : ""}
                        </span>
                      </td>
                      <td>{price(s.price)}</td>
                      {HORIZONS.map(([k]) => (
                        <td key={k}>{ret(s.returns[k])}</td>
                      ))}
                      <td>
                        <Backtest s={s} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="disclaimer">報酬從提示當天的收盤價算起。{data.disclaimer}。</p>
        </section>
      )}
    </div>
  );
}
