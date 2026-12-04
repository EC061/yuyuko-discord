import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { chartTooltipStyle, seriesColors } from "../../lib/chartStyle";
import { useTheme } from "../../lib/themes";
import type { AdminCalibrationResponse, AdminWhatIfResponse, Lang, RatingFactorKey } from "../../types";
import { errorText, PanelState, type AdminCall } from "./adminShared";

const CLASSES = ["Destroyer", "Cruiser", "Battleship", "AirCarrier", "Submarine"] as const;
type ShipClass = (typeof CLASSES)[number];
const KEYS: RatingFactorKey[] = ["X", "D", "K", "S", "O", "T", "A"];

const CLASS_LABEL: Record<string, [string, string]> = {
  Destroyer: ["驱逐", "Destroyer"],
  Cruiser: ["巡洋", "Cruiser"],
  Battleship: ["战列", "Battleship"],
  AirCarrier: ["航母", "Carrier"],
  Submarine: ["潜艇", "Submarine"],
};
const FACTOR_LABEL: Record<RatingFactorKey, [string, string]> = {
  X: ["经验（回放）", "XP (replay)"],
  D: ["伤害", "Damage"],
  K: ["击杀", "Kills"],
  S: ["点亮", "Spotting"],
  O: ["占点", "Objectives"],
  T: ["承伤/存活", "Tanking"],
  A: ["防空", "Anti-air"],
};
const SOURCE_LABEL: Record<string, [string, string]> = {
  wows_numbers_exact: ["精确期望值", "exact expected"],
  tier_class_median: ["同级同类中位数", "tier/class median"],
  prior_fallback: ["内置先验", "built-in prior"],
  unknown: ["未知", "unknown"],
};
const TIER_LABEL: Record<string, [string, string]> = {
  replay_verified: ["回放", "Replay"],
  api_exact: ["API 单局", "API exact"],
  api_diluted: ["API 多局", "API diluted"],
};

type Draft = Record<ShipClass, Record<RatingFactorKey, string>>;

function draftFrom(weights: AdminCalibrationResponse["current_weights"]): Draft {
  const out = {} as Draft;
  for (const c of CLASSES) {
    out[c] = {} as Record<RatingFactorKey, string>;
    for (const k of KEYS) out[c][k] = String(weights[c]?.[k] ?? 0);
  }
  return out;
}

function parseDraft(d: Record<RatingFactorKey, string>): { values: Record<RatingFactorKey, number>; errors: Set<RatingFactorKey>; sum: number } {
  const values = {} as Record<RatingFactorKey, number>;
  const errors = new Set<RatingFactorKey>();
  for (const k of KEYS) {
    const raw = d[k].trim();
    const v = raw === "" ? NaN : Number(raw);
    if (!Number.isFinite(v) || v < 0 || v > 1) errors.add(k);
    values[k] = Number.isFinite(v) ? v : 0;
  }
  const sum = KEYS.reduce((a, k) => a + (errors.has(k) ? 0 : values[k]), 0);
  return { values, errors, sum };
}

export function AdminCalibration({
  lang,
  call,
  accountId,
  refreshNonce,
}: {
  lang: Lang;
  call: AdminCall;
  accountId?: string | null;
  refreshNonce: number;
}) {
  const zh = lang === "zh";
  const { tokens } = useTheme();
  const [days, setDays] = useState(30);
  const [data, setData] = useState<AdminCalibrationResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState<{ res: Parameters<typeof errorText>[0] } | null>(null);
  const reqRef = useRef(0);

  const load = useCallback(async () => {
    const id = ++reqRef.current;
    setLoading(true);
    setFailed(null);
    const qs = new URLSearchParams({ days: String(days) });
    if (accountId) qs.set("account_id", accountId);
    const res = await call<AdminCalibrationResponse>("GET", `/api/v1/admin/rating/calibration?${qs.toString()}`);
    if (id !== reqRef.current) return;
    setLoading(false);
    if (!res || !res.ok || !res.body) {
      setFailed({ res });
      return;
    }
    setData(res.body);
  }, [call, days, accountId]);

  useEffect(() => {
    setData(null);
  }, [days, accountId]);
  useEffect(() => {
    void load();
  }, [load, refreshNonce]);

  // ---------- what-if ----------
  const [draft, setDraft] = useState<Draft | null>(null);
  const [cls, setCls] = useState<ShipClass>("Cruiser");
  const [result, setResult] = useState<{ body: AdminWhatIfResponse; key: string } | null>(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const runReq = useRef(0);

  useEffect(() => {
    if (data && !draft) setDraft(draftFrom(data.current_weights));
  }, [data, draft]);

  const parsed = useMemo(() => (draft ? Object.fromEntries(CLASSES.map((c) => [c, parseDraft(draft[c])])) : null) as
    | Record<ShipClass, ReturnType<typeof parseDraft>>
    | null, [draft]);
  const edited = useMemo(() => {
    if (!draft || !data || !parsed) return new Set<ShipClass>();
    return new Set(
      CLASSES.filter(
        (c) =>
          parsed[c].errors.size > 0 ||
          KEYS.some((k) => draft[c][k].trim() === "" || Number(draft[c][k]) !== (data.current_weights[c]?.[k] ?? 0))
      )
    );
  }, [draft, data, parsed]);
  const invalidClasses = parsed ? CLASSES.filter((c) => parsed[c].errors.size > 0 || parsed[c].sum <= 0) : [...CLASSES];
  const invalid = invalidClasses.length > 0;
  const paramsKey = JSON.stringify({ days, accountId: accountId ?? null, draft, refreshNonce });
  const stale = result !== null && result.key !== paramsKey;
  useEffect(() => {
    setRunError(null);
  }, [paramsKey]);

  const run = async () => {
    if (!parsed || invalid || running) return;
    const id = ++runReq.current;
    setRunning(true);
    setRunError(null);
    const key = paramsKey;
    const weights = Object.fromEntries(CLASSES.map((c) => [c, parsed[c].values]));
    const res = await call<AdminWhatIfResponse>("POST", "/api/v1/admin/rating/whatif", {
      days,
      ...(accountId ? { account_id: accountId } : {}),
      weights,
    });
    if (id !== runReq.current) return;
    setRunning(false);
    if (!res || !res.ok || !res.body) {
      setRunError(
        res?.status === 429
          ? zh
            ? "模拟次数已达上限（每小时 30 次），请稍后再试。"
            : "What-if limit reached (30 per hour) — try again later."
          : errorText(res, zh)
      );
      return;
    }
    setResult({ body: res.body, key });
  };

  const tooltip = chartTooltipStyle(tokens);
  const axisTick = { fill: tokens.chartAxis, fontSize: 10 };
  const colors = seriesColors(tokens);
  const classRows = useMemo(
    () =>
      Object.entries(data?.by_class ?? {}).map(([k, v]) => ({
        label: CLASS_LABEL[k] ? (zh ? CLASS_LABEL[k][0] : CLASS_LABEL[k][1]) : k,
        mean: v.mean,
        count: v.count,
      })),
    [data, zh]
  );
  const histRows = useMemo(() => (data?.overall.histogram ?? []).map((n, i) => ({ label: `${i}–${i + 1}`, n })), [data]);
  const sourceTotal = Object.values(data?.expected_source_mix ?? {}).reduce((a, b) => a + b, 0);

  return (
    <div className="space-y-3" data-testid="admin-calibration">
      <div className="flex items-center gap-2 flex-wrap">
        <div className="text-[12px] text-[var(--text-muted)]">
          {zh ? "均值应接近 5.0；明显偏低说明模型在压分。" : "Means should sit near 5.0; clearly lower means the model deflates."}
          {data?.truncated && (
            <span className="ml-2 text-[var(--warning)]">{zh ? "（对局过多，仅统计最近 3000 局）" : "(capped at the latest 3,000 matches)"}</span>
          )}
        </div>
        <label className="ml-auto text-[12px] inline-flex items-center gap-1.5">
          {zh ? "最近" : "Last"}
          <select className="field !py-0.5 !w-auto" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[7, 30, 90].map((d) => (
              <option key={d} value={d}>
                {d} {zh ? "天" : "days"}
              </option>
            ))}
          </select>
        </label>
      </div>

      {failed || (loading && !data) ? (
        <div className="card p-3.5">
          <PanelState loading={loading} error={failed ? errorText(failed.res, zh) : null} empty={false} zh={zh} onRetry={() => void load()} height={140} />
        </div>
      ) : data && data.overall.count === 0 ? (
        <div className="card p-3.5">
          <PanelState loading={false} error={null} empty zh={zh} onRetry={() => void load()} emptyText={zh ? "此时间段内没有 v2 评分数据" : "No v2 ratings in this window"} />
        </div>
      ) : data ? (
        <div className={`space-y-3 ${loading ? "opacity-60" : ""}`}>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-calib-class">
              <figcaption id="admin-calib-class" className="text-[12px] font-semibold mb-2">
                {zh ? "各舰种平均评分（虚线 = 5.0）" : "Mean rating by class (dashed = 5.0)"}
                <span className="sr-only">
                  . {classRows.map((r) => `${r.label} ${r.mean?.toFixed(2) ?? "—"} (${r.count})`).join(", ")}
                </span>
              </figcaption>
              <div className="h-[180px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={classRows} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
                    <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                    <YAxis domain={[0, 10]} tick={axisTick} axisLine={false} tickLine={false} />
                    <ReferenceLine y={5} stroke={tokens.textMuted} strokeDasharray="4 4" />
                    <Tooltip {...tooltip} cursor={{ fill: tokens.bgSubtle }} />
                    <Bar dataKey="mean" name={zh ? "平均评分" : "Mean rating"} fill={colors[0]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </figure>
            <figure className="card p-3.5 min-w-0 m-0" aria-labelledby="admin-calib-hist">
              <figcaption id="admin-calib-hist" className="text-[12px] font-semibold mb-2">
                {zh ? "评分分布（全部）" : "Rating distribution (all)"}
                <span className="sr-only">
                  . {zh ? "均值" : "mean"} {data.overall.mean?.toFixed(2) ?? "—"}, {zh ? "中位数" : "median"} {data.overall.median?.toFixed(2) ?? "—"}, n={data.overall.count}
                  {histRows.filter((h) => h.n > 0).map((h) => `; ${h.label}: ${h.n}`).join("")}
                </span>
              </figcaption>
              <div className="h-[180px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={histRows} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
                    <CartesianGrid stroke={tokens.chartGrid} strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="label" tick={axisTick} axisLine={{ stroke: tokens.chartGrid }} tickLine={false} />
                    <YAxis allowDecimals={false} tick={axisTick} axisLine={false} tickLine={false} />
                    <Tooltip {...tooltip} cursor={{ fill: tokens.bgSubtle }} />
                    <Bar dataKey="n" name={zh ? "人次" : "Rows"} fill={colors[2]} isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </figure>
          </div>

          <div className="card overflow-x-auto">
            <table className="w-full text-[12px]" data-testid="admin-calib-table">
              <caption className="text-left text-[12px] font-semibold px-3.5 pt-3 pb-1">
                {zh ? "按舰种 × 数据来源" : "By class × signal tier"}
                <span className="ml-2 font-normal text-[var(--text-muted)]">
                  {zh ? "期望值来源：" : "Expected values: "}
                  {Object.entries(data.expected_source_mix)
                    .map(([k, v]) => `${SOURCE_LABEL[k] ? (zh ? SOURCE_LABEL[k][0] : SOURCE_LABEL[k][1]) : k} ${sourceTotal ? Math.round((v / sourceTotal) * 100) : 0}%`)
                    .join(" · ")}
                </span>
              </caption>
              <thead>
                <tr className="text-left text-[var(--text-muted)]">
                  <th scope="col" className="px-3.5 py-1.5 font-medium">{zh ? "舰种" : "Class"}</th>
                  <th scope="col" className="px-2 py-1.5 font-medium">{zh ? "来源" : "Tier"}</th>
                  <th scope="col" className="px-2 py-1.5 font-medium text-right">n</th>
                  <th scope="col" className="px-2 py-1.5 font-medium text-right">{zh ? "均值" : "Mean"}</th>
                  <th scope="col" className="px-2 py-1.5 font-medium text-right">{zh ? "中位数" : "Median"}</th>
                  <th scope="col" className="px-3.5 py-1.5 font-medium text-right">p10–p90</th>
                </tr>
              </thead>
              <tbody>
                {data.by_class_tier.map((g) => (
                  <tr key={`${g.ship_type}:${g.signal_tier}`} className="border-t border-[var(--border-color)]">
                    <td className="px-3.5 py-1.5">{CLASS_LABEL[g.ship_type] ? (zh ? CLASS_LABEL[g.ship_type][0] : CLASS_LABEL[g.ship_type][1]) : g.ship_type}</td>
                    <td className="px-2 py-1.5">{TIER_LABEL[g.signal_tier] ? (zh ? TIER_LABEL[g.signal_tier][0] : TIER_LABEL[g.signal_tier][1]) : g.signal_tier || "—"}</td>
                    <td className="px-2 py-1.5 text-right num">{g.count}</td>
                    <td className="px-2 py-1.5 text-right num">{g.mean?.toFixed(2) ?? "—"}</td>
                    <td className="px-2 py-1.5 text-right num">{g.median?.toFixed(2) ?? "—"}</td>
                    <td className="px-3.5 py-1.5 text-right num">
                      {g.p10?.toFixed(1) ?? "—"}–{g.p90?.toFixed(1) ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {draft && parsed && (
            <section className="card p-3.5 space-y-3" aria-labelledby="admin-whatif-title">
              <div className="flex items-center gap-2 flex-wrap">
                <h3 id="admin-whatif-title" className="text-[12.5px] font-semibold m-0">
                  {zh ? "权重模拟（What-if）" : "What-if: candidate weights"}
                </h3>
                <span className="chip chip-warn">{zh ? "近似估算" : "Approximate"}</span>
                <label className="ml-auto text-[12px] inline-flex items-center gap-1.5">
                  {zh ? "舰种" : "Class"}
                  <select className="field !py-0.5 !w-auto" value={cls} onChange={(e) => setCls(e.target.value as ShipClass)}>
                    {CLASSES.map((c) => (
                      <option key={c} value={c}>
                        {zh ? CLASS_LABEL[c][0] : CLASS_LABEL[c][1]}
                        {invalidClasses.includes(c) ? (zh ? "（有误）" : " (invalid)") : edited.has(c) ? " *" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  className="btn"
                  onClick={() => setDraft((d) => (d && data ? { ...d, [cls]: draftFrom(data.current_weights)[cls] } : d))}
                  disabled={!edited.has(cls)}
                >
                  {zh ? "恢复当前权重" : "Reset to current"}
                </button>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-7 gap-2">
                {KEYS.map((k) => {
                  const bad = parsed[cls].errors.has(k);
                  const share = parsed[cls].sum > 0 && !bad ? (parsed[cls].values[k] / parsed[cls].sum) * 100 : null;
                  const inputId = `whatif-${cls}-${k}`;
                  return (
                    <div key={k} className="min-w-0">
                      <label htmlFor={inputId} className="block text-[11px] text-[var(--text-muted)] truncate" title={zh ? FACTOR_LABEL[k][0] : FACTOR_LABEL[k][1]}>
                        {zh ? FACTOR_LABEL[k][0] : FACTOR_LABEL[k][1]}
                      </label>
                      <input
                        id={inputId}
                        type="number"
                        step="0.01"
                        min={0}
                        max={1}
                        className="field w-full num"
                        value={draft[cls][k]}
                        aria-invalid={bad || parsed[cls].sum <= 0}
                        aria-describedby={[bad ? `${inputId}-err` : "", parsed[cls].sum <= 0 ? "whatif-sum" : ""].filter(Boolean).join(" ") || undefined}
                        onChange={(e) => setDraft((d) => (d ? { ...d, [cls]: { ...d[cls], [k]: e.target.value } } : d))}
                      />
                      <div className="text-[10.5px] num text-[var(--text-muted)]">
                        {bad ? (
                          <span id={`${inputId}-err`} className="text-[var(--danger)]">
                            {draft[cls][k].trim() === "" ? (zh ? "必填" : "Required") : zh ? "0–1 之间" : "0–1 only"}
                          </span>
                        ) : (
                          `${share === null ? "—" : share.toFixed(0)}%`
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
              <div className="flex items-center gap-2 flex-wrap text-[12px]">
                <span id="whatif-sum" role="status" className={parsed[cls].sum <= 0 ? "text-[var(--danger)]" : "text-[var(--text-muted)]"}>
                  {zh ? "合计" : "Sum"} {parsed[cls].sum.toFixed(2)}
                  {parsed[cls].sum <= 0
                    ? zh ? "（必须大于 0）" : " (must be > 0)"
                    : zh ? "（按比例归一化；API 单局行会把经验权重并入伤害）" : " (normalised; API rows move the XP weight into Damage)"}
                </span>
                {edited.size > 0 && (
                  <span className="text-[var(--text-muted)]">
                    {zh ? "已修改：" : "Edited: "}
                    {[...edited].map((c) => (zh ? CLASS_LABEL[c][0] : CLASS_LABEL[c][1])).join(", ")}
                  </span>
                )}
                {invalid && (
                  <span id="whatif-invalid" className="text-[var(--danger)]">
                    {zh ? "请先修正：" : "Fix: "}
                    {invalidClasses.map((c) => (zh ? CLASS_LABEL[c][0] : CLASS_LABEL[c][1])).join(", ")}
                  </span>
                )}
                <button
                  type="button"
                  className="btn btn-primary ml-auto"
                  onClick={() => void run()}
                  disabled={invalid || running}
                  aria-busy={running}
                  aria-describedby={invalid ? "whatif-invalid" : undefined}
                >
                  {running ? (zh ? "计算中…" : "Running…") : zh ? "运行模拟" : "Run what-if"}
                </button>
              </div>
              {runError && (
                <p className="text-[12px] text-[var(--danger)]" role="alert">
                  {runError}
                </p>
              )}
              {result && (
                <div className={stale ? "opacity-50" : ""} data-testid="admin-whatif-result">
                  <div className="text-[11.5px] text-[var(--text-muted)] mb-1" aria-live="polite">
                    {stale
                      ? zh
                        ? "参数已更改，结果已过期，请重新运行。"
                        : "Parameters changed — result is stale, run again."
                      : zh
                        ? "按已存储的因子比率重新计分（近似；不改变线上模型）。"
                        : "Re-scored from stored factor ratios (approximate; the live model is unchanged)."}
                    {result.body.unsupported_rows > 0 &&
                      (zh
                        ? ` ${result.body.unsupported_rows} 行含无法评估的因子权重，已忽略该部分。`
                        : ` ${result.body.unsupported_rows} rows had weight on factors with no stored ratio (ignored).`)}
                    {result.body.incompatible_rows > 0 &&
                      (zh
                        ? ` ${result.body.incompatible_rows} 行由旧版评分模型计算，未参与对比。`
                        : ` ${result.body.incompatible_rows} rows were rated by an earlier model revision and are excluded.`)}
                    {result.body.unusable_rows > 0 &&
                      (zh
                        ? ` ${result.body.unusable_rows} 行在新权重下没有可用因子，已排除。`
                        : ` ${result.body.unusable_rows} rows had no usable factor under these weights and are excluded.`)}
                  </div>
                  <table className="w-full text-[12px]">
                    <caption className="sr-only">{zh ? "模拟结果（按舰种）" : "What-if result by class"}</caption>
                    <thead>
                      <tr className="text-left text-[var(--text-muted)]">
                        <th scope="col" className="py-1 font-medium">{zh ? "舰种" : "Class"}</th>
                        <th scope="col" className="py-1 font-medium text-right">n</th>
                        <th scope="col" className="py-1 font-medium text-right">{zh ? "当前均值（0–10）" : "Current mean (0–10)"}</th>
                        <th scope="col" className="py-1 font-medium text-right">{zh ? "模拟均值" : "Candidate mean"}</th>
                        <th scope="col" className="py-1 font-medium text-right">Δ</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(result.body.by_class).map(([c, r]) => {
                        const d = r.candidate_mean - r.current_mean;
                        return (
                          <tr key={c} className="border-t border-[var(--border-color)]">
                            <td className="py-1">{CLASS_LABEL[c] ? (zh ? CLASS_LABEL[c][0] : CLASS_LABEL[c][1]) : c}</td>
                            <td className="py-1 text-right num">{r.count}</td>
                            <td className="py-1 text-right num">{r.current_mean.toFixed(2)}</td>
                            <td className="py-1 text-right num">{r.candidate_mean.toFixed(2)}</td>
                            <td className="py-1 text-right num">
                              {d > 0 ? "+" : d < 0 ? "−" : ""}
                              {Math.abs(d).toFixed(2)}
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
      ) : null}
    </div>
  );
}
