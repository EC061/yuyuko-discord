import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartTooltipStyle, seriesColors } from "../../lib/chartStyle";
import { useTheme } from "../../lib/themes";
import type { AdminOverviewKpis, AdminOverviewResponse, AdminWindow, Lang } from "../../types";
import { adminWindowOptions, bucketWord, errorText, fmtBytes, fmtPct, PanelState, utcDayLabel, type AdminCall } from "./adminShared";

type Direction = "up_good" | "down_good" | "neutral";

interface KpiDef {
  key: string;
  label: string;
  value: string;
  cur: number | null;
  prev: number | null;
  dir: Direction;
  pct?: boolean;
  note?: string;
}

function Delta({ cur, prev, dir, pct, zh }: { cur: number | null; prev: number | null; dir: Direction; pct?: boolean; zh: boolean }) {
  if (cur === null || prev === null) return <span className="text-[11px] text-[var(--text-muted)]">—</span>;
  const diff = cur - prev;
  if (diff === 0 || (pct && Math.abs(diff) < 0.0005)) return <span className="text-[11px] text-[var(--text-muted)]">{zh ? "持平" : "no change"}</span>;
  let text: string;
  if (pct) text = `${diff > 0 ? "+" : "−"}${Math.abs(diff * 100).toFixed(1)} ${zh ? "个百分点" : "pts"}`;
  else if (prev === 0) text = `${diff > 0 ? "+" : "−"}${Math.abs(diff).toLocaleString()}`;
  else text = `${diff > 0 ? "+" : "−"}${Math.abs((diff / prev) * 100).toFixed(0)}%`;
  const good = dir === "neutral" ? null : (dir === "up_good") === diff > 0;
  const color = good === null ? "var(--text-muted)" : good ? "var(--success)" : "var(--danger)";
  const sr =
    (diff > 0 ? (zh ? "上升" : "increase") : zh ? "下降" : "decrease") +
    (good === null ? "" : good ? (zh ? "，向好" : ", better") : zh ? "，变差" : ", worse");
  return (
    <span className="text-[11px] num" style={{ color }}>
      <span aria-hidden="true">{diff > 0 ? "▲" : "▼"}</span>
      <span className="sr-only">{sr} </span> {text} <span className="text-[var(--text-muted)]">{zh ? "较上期" : "vs prev"}</span>
    </span>
  );
}

export function AdminOverview({
  lang,
  call,
  accountId,
  refreshNonce,
}: {
  lang: Lang;
  call: AdminCall;
  /** Scope to one app account (global player filter); null = whole platform. */
  accountId?: string | null;
  refreshNonce: number;
}) {
  const zh = lang === "zh";
  const { tokens } = useTheme();
  const [win, setWin] = useState<AdminWindow>("7d");
  const [data, setData] = useState<AdminOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<{ res: Parameters<typeof errorText>[0] } | null>(null);
  const error = failed ? errorText(failed.res, zh) : null;
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    const id = ++reqRef.current;
    setLoading(true);
    setFailed(null);
    const qs = new URLSearchParams({ window: win });
    if (accountId) qs.set("account_id", accountId);
    const res = await call<AdminOverviewResponse>("GET", `/api/v1/admin/stats/overview?${qs.toString()}`);
    if (id !== reqRef.current) return;
    setLoading(false);
    if (!res || !res.ok || !res.body) {
      setFailed({ res });
      return;
    }
    setData(res.body);
  }, [call, win, accountId]);

  // Different window / scope: drop the old numbers so they never show under the new params.
  useEffect(() => {
    setData(null);
  }, [win, accountId]);

  // Refresh keeps the current numbers on screen (dimmed) while refetching.
  useEffect(() => {
    void load();
  }, [load, refreshNonce]);

  const k: AdminOverviewKpis | null = data?.kpis.current ?? null;
  const p: AdminOverviewKpis | null = data?.kpis.previous ?? null;
  const scoped = Boolean(accountId);

  const kpis: KpiDef[] = useMemo(() => {
    if (!k || !data) return [];
    return [
      {
        key: "sessions",
        label: scoped ? (zh ? "会话活跃次数" : "Active sessions") : zh ? "活跃用户（会话）" : "Active users (sessions)",
        value: k.session_activity.toLocaleString(),
        cur: k.session_activity,
        prev: p?.session_activity ?? null,
        dir: "up_good",
      },
      { key: "matches", label: zh ? "对局数" : "Matches", value: k.matches.toLocaleString(), cur: k.matches, prev: p?.matches ?? null, dir: "up_good" },
      {
        key: "replay",
        label: zh ? "回放附加率" : "Replay attach rate",
        value: fmtPct(k.replay_attach_rate),
        cur: k.replay_attach_rate,
        prev: p?.replay_attach_rate ?? null,
        dir: "up_good",
        pct: true,
        note: zh ? `${k.replay_matches}/${k.finished_matches} 局` : `${k.replay_matches}/${k.finished_matches} games`,
      },
      {
        key: "ai",
        label: zh ? "AI 复盘（LLM）" : "AI reviews (LLM)",
        value: k.ai_ready.toLocaleString(),
        cur: k.ai_ready,
        prev: p?.ai_ready ?? null,
        dir: "up_good",
        note: zh ? `进行中 ${k.ai_pending}` : `${k.ai_pending} pending`,
      },
      {
        key: "fallback",
        label: zh ? "AI 回退占比（当前缓存）" : "AI fallback (cache state)",
        value: fmtPct(k.ai_fallback_state_ratio),
        cur: k.ai_fallback_state_ratio,
        prev: p?.ai_fallback_state_ratio ?? null,
        dir: "down_good",
        pct: true,
      },
      scoped
        ? {
            key: "wg",
            label: zh ? "WG 授权" : "WG authorizations",
            value: data.wg_auth.active.toLocaleString(),
            cur: null,
            prev: null,
            dir: "neutral",
            note: zh ? `7 天内到期 ${data.wg_auth.expiring_7d}` : `${data.wg_auth.expiring_7d} expiring in 7d`,
          }
        : {
            key: "new",
            label: zh ? "新注册用户" : "New accounts",
            value: k.new_accounts.toLocaleString(),
            cur: k.new_accounts,
            prev: p?.new_accounts ?? null,
            dir: "up_good",
            note: zh
              ? `WG 授权 ${data.wg_auth.active} · 7 天内到期 ${data.wg_auth.expiring_7d}`
              : `WG auth ${data.wg_auth.active} · ${data.wg_auth.expiring_7d} expiring`,
          },
    ];
  }, [k, p, data, scoped, zh]);

  const realms = useMemo(() => {
    const set = new Set<string>();
    for (const d of data?.series ?? []) Object.keys(d.by_realm).forEach((r) => set.add(r));
    return [...set].sort();
  }, [data]);
  const longSpan = data ? data.until - data.since > 330 * 86400 : false;
  const chartRows = useMemo(
    () =>
      (data?.series ?? []).map((d) => ({
        label: utcDayLabel(d.day, longSpan),
        ...Object.fromEntries(realms.map((r) => [r.toUpperCase(), d.by_realm[r] ?? 0])),
        attach: d.replay_attach_rate === null ? null : Math.round(d.replay_attach_rate * 1000) / 10,
        ai_ready: d.ai_ready,
        ai_failed: d.ai_failed,
      })),
    [data, realms, longSpan]
  );
  const colors = seriesColors(tokens);
  const tooltip = chartTooltipStyle(tokens);
  const axisTick = { fill: tokens.chartAxis, fontSize: 10 };
  const legendText = (value: string) => <span style={{ color: tokens.textSecondary }}>{value}</span>;
  const noMatches = (data?.series ?? []).every((d) => d.matches === 0);
  const noAi = (data?.series ?? []).every((d) => d.ai_ready === 0 && d.ai_failed === 0);

  const windows = adminWindowOptions(zh);
  const bucket = bucketWord(data?.bucket_sec, zh);
  const hasPrevious = Boolean(p);

  return (
    <div className="space-y-3" data-testid="admin-overview">
      <div className="flex items-center gap-2 flex-wrap">
        <div className="text-[12px] text-[var(--text-muted)]">
          {scoped && data?.scope
            ? zh
              ? `仅统计：${data.scope.label}`
              : `Scoped to: ${data.scope.label}`
            : zh
              ? "全平台"
              : "Whole platform"}
          {data && (
            <span className="ml-2">
              · {bucket.per}
              {!data.kpis.previous && (zh ? " · 无对比周期" : " · no comparison period")}
            </span>
          )}
        </div>
        <div className="ml-auto shrink-0 inline-flex rounded-[6px] border border-[var(--border-color)] overflow-hidden" role="group" aria-label={zh ? "时间范围" : "Time window"}>
          {windows.map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-pressed={win === id}
              onClick={() => setWin(id)}
              className={`px-2.5 py-1 text-[12px] whitespace-nowrap cursor-pointer ${
                win === id ? "bg-[var(--bg-subtle)] font-semibold text-[var(--text-primary)]" : "text-[var(--text-secondary)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {error || (loading && !data) ? (
        <div className="card p-3.5">
          <PanelState loading={loading} error={error} empty={false} zh={zh} onRetry={() => void load()} height={120} />
        </div>
      ) : (
        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
          {kpis.map((d) => (
            <div key={d.key} className="card p-3.5 flex flex-col gap-1 min-w-0" data-testid={`admin-kpi-${d.key}`}>
              <span className="meta truncate" title={d.label}>{d.label}</span>
              <span className="kpi-value num">{d.value}</span>
              {hasPrevious && (d.cur !== null || d.prev !== null) ? <Delta cur={d.cur} prev={d.prev} dir={d.dir} pct={d.pct} zh={zh} /> : null}
              {d.note && <span className="text-[11px] text-[var(--text-muted)] truncate">{d.note}</span>}
            </div>
          ))}
        </div>
      )}

      {data && (
        <div className={`grid grid-cols-1 lg:grid-cols-2 gap-3 ${loading ? "opacity-60" : ""}`}>
          <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-fig-realm">
            <figcaption id="admin-fig-realm" className="text-[12px] font-semibold mb-2">{zh ? `${bucket.adj}对局（按服务器）` : `Matches ${bucket.adj} by realm`}</figcaption>
            {noMatches ? (
              <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void load()} />
            ) : (
              <div className="h-[180px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartRows} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
                    <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                    <YAxis allowDecimals={false} tick={axisTick} axisLine={false} tickLine={false} />
                    <Tooltip {...tooltip} cursor={{ fill: tokens.bgSubtle }} />
                    <Legend wrapperStyle={{ fontSize: 11 }} formatter={legendText} />
                    {realms.map((r, i) => (
                      <Bar key={r} dataKey={r.toUpperCase()} stackId="r" fill={colors[i % colors.length]} isAnimationActive={false} />
                    ))}
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </figure>

          <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-fig-attach">
            <figcaption id="admin-fig-attach" className="text-[12px] font-semibold mb-2">{zh ? `${bucket.adj}回放附加率 (%)` : `Replay attach rate ${bucket.adj} (%)`}</figcaption>
            {noMatches ? (
              <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void load()} />
            ) : (
              <div className="h-[180px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartRows} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                    <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                    <YAxis domain={[0, 100]} tick={axisTick} axisLine={false} tickLine={false} />
                    <Tooltip {...tooltip} formatter={(v) => (v === null || v === undefined ? "—" : `${v}%`)} />
                    <Line dataKey="attach" name={zh ? "附加率" : "Attach rate"} stroke={colors[0]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}
          </figure>

          {!scoped && (
            <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-fig-ai">
              <figcaption id="admin-fig-ai" className="text-[12px] font-semibold mb-2">
                {zh ? `${bucket.adj} AI 复盘（LLM 成功 vs 回退）` : `AI reviews ${bucket.adj} (LLM vs fallback)`}
              </figcaption>
              {noAi ? (
                <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void load()} />
              ) : (
                <div className="h-[180px] w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={chartRows} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
                      <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                      <YAxis allowDecimals={false} tick={axisTick} axisLine={false} tickLine={false} />
                      <Tooltip {...tooltip} cursor={{ fill: tokens.bgSubtle }} />
                      <Legend wrapperStyle={{ fontSize: 11 }} formatter={legendText} />
                      <Bar dataKey="ai_ready" name={zh ? "LLM 成功" : "LLM ready"} stackId="ai" fill={tokens.success} isAnimationActive={false} />
                      <Bar dataKey="ai_failed" name={zh ? "回退" : "Fallback"} stackId="ai" fill={tokens.danger} isAnimationActive={false} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </figure>
          )}

          <section className="card p-3.5 min-w-0" aria-label={zh ? "运行状态" : "Health"}>
            <div className="text-[12px] font-semibold mb-2">
              {zh ? "运行状态" : "Health"}{" "}
              <span className="font-normal text-[var(--text-muted)]">{zh ? "（当前服务进程）" : "(this server process)"}</span>
            </div>
            <dl className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1.5 text-[12px]" data-testid="admin-health">
              <HealthRow
                label={zh ? "LLM 熔断器" : "LLM circuit breaker"}
                status={!data.health.llm.enabled ? "muted" : data.health.llm.circuit_open ? "bad" : data.health.llm.consecutive_failures > 0 ? "warn" : "ok"}
                value={
                  !data.health.llm.enabled
                    ? zh ? "未启用" : "disabled"
                    : data.health.llm.circuit_open
                      ? zh ? "已熔断" : "open"
                      : `${zh ? "正常" : "closed"} · ${data.health.llm.consecutive_failures} ${zh ? "次连续失败" : "consecutive failures"}`
                }
              />
              <HealthRow
                label={zh ? "超时未结算对局" : "Post-game backlog"}
                status={data.postgame_backlog > 0 ? "warn" : "ok"}
                value={zh ? `${data.postgame_backlog} 局` : `${data.postgame_backlog} matches`}
              />
              <HealthRow label={zh ? "后台任务" : "Worker"} status={statusOf(data.health.worker)} value={statusLabel(data.health.worker, zh)} />
              <HealthRow label="Discord" status={statusOf(data.health.discord)} value={statusLabel(data.health.discord, zh)} />
              <HealthRow label={zh ? "数据库大小" : "Database size"} status="muted" value={fmtBytes(data.db_bytes)} />
            </dl>
          </section>
        </div>
      )}
    </div>
  );
}

function statusLabel(v: string | null | undefined, zh: boolean): string {
  if (v === "ok") return zh ? "正常" : "ok";
  if (v === "degraded") return zh ? "异常" : "degraded";
  if (v === "disabled") return zh ? "未启用" : "disabled";
  return "—";
}

function statusOf(v: string | null | undefined): "ok" | "warn" | "bad" | "muted" {
  if (v === "ok") return "ok";
  if (v === "degraded") return "bad";
  return "muted";
}

function HealthRow({ label, value, status }: { label: string; value: string; status: "ok" | "warn" | "bad" | "muted" }) {
  const color =
    status === "ok" ? "var(--success)" : status === "warn" ? "var(--warning)" : status === "bad" ? "var(--danger)" : "var(--text-muted)";
  const word = status === "ok" ? "OK" : status === "warn" ? "warning" : status === "bad" ? "error" : "n/a";
  return (
    <>
      <dt className="flex items-center gap-1.5 min-w-0">
        <span className="inline-block w-2 h-2 rounded-full shrink-0" style={{ background: color }} aria-hidden="true" />
        <span className="truncate">{label}</span>
      </dt>
      <dd className="m-0 text-[var(--text-secondary)] text-right num">
        <span className="sr-only">{word} </span>
        {value}
      </dd>
    </>
  );
}
