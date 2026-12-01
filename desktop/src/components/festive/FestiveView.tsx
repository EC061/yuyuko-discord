import React, { useCallback, useEffect, useRef, useState } from "react";
import { domToBlob } from "modern-screenshot";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Compass,
  Gift,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Ship,
  Snowflake,
} from "lucide-react";
import { apiRequest } from "../../lib/bridge";
import type { CurrencyCode, Lang, Realm, WowsBinding } from "../../types";
import type {
  FestiveSnapshotResponse,
  PersistedFestiveState,
  WgAuthorizationItem,
} from "../../types/festive";
import { BoxSimulatorTab } from "./BoxSimulatorTab";
import { SantaPoolTab } from "./SantaPoolTab";
import { SmartPlannerTab } from "./SmartPlannerTab";
import { SnowflakesTab } from "./SnowflakesTab";
import { WgAuthModal } from "./WgAuthModal";

type FestiveSubTab = "snowflakes" | "pool" | "simulator" | "planner";

interface Props {
  lang: Lang;
  currency: CurrencyCode;
  onChangeCurrency: (c: CurrencyCode) => void;
  defaultRealm: Realm;
  bindings: WowsBinding[];
  wgAuthEventSeq: number;
  onRefreshAccount?: () => Promise<void>;
}

const DEFAULT_PERSISTED_STATE: PersistedFestiveState = {
  clanCoalPct: 10,
  clanSteelPct: 10,
  whatIfOwnedIds: [],
  wishlistIds: [],
  paymentPath: "real_money",
  birthdayMode: "none",
  birthdayTopupDubs: 75000,
  startingDubValuation: "standard",
  goal: "max_ships",
  cashBudgetMajor: "200",
  boxCounts: {
    santas_ultra_gift: 20,
    santas_mega_gift: 0,
    santas_gift: 0,
  },
  reinvestDoubloons: false,
  pityCounters: {
    santas_ultra_gift: 0,
    santas_mega_gift: 0,
    santas_gift: 0,
    golden_gift: 0,
  },
  walletManual: {
    doubloonsOverride: null,
    coal: 0,
    steel: 0,
    creditsOverride: null,
    freeXpOverride: null,
    researchPoints: 0,
    communityTokens: 0,
    hasResourceCoupon25: true,
    hasDoubloonCoupon25: true,
  },
  guardrails: {
    allowSteelScrub: false,
    allowSteelToCoal: false,
    steelReserveGoal: 0,
    includeRbReset: false,
    rbDoubleBonus: true,
    researchedUnboughtT10: 0,
  },
  customPricesMinor: {},
};

function storageKeyFor(realm: string, accountId: number, seasonId: string): string {
  return `wsp.festive.v2.${seasonId}.${realm}.${accountId}`;
}

function loadPersistedState(key: string): PersistedFestiveState {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return DEFAULT_PERSISTED_STATE;
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_PERSISTED_STATE,
      ...parsed,
      boxCounts: { ...DEFAULT_PERSISTED_STATE.boxCounts, ...(parsed.boxCounts || {}) },
      pityCounters: { ...DEFAULT_PERSISTED_STATE.pityCounters, ...(parsed.pityCounters || {}) },
      walletManual: { ...DEFAULT_PERSISTED_STATE.walletManual, ...(parsed.walletManual || {}) },
      guardrails: { ...DEFAULT_PERSISTED_STATE.guardrails, ...(parsed.guardrails || {}) },
      customPricesMinor: parsed.customPricesMinor || {},
    };
  } catch {
    return DEFAULT_PERSISTED_STATE;
  }
}

export const FestiveView: React.FC<Props> = ({
  lang,
  currency,
  onChangeCurrency,
  defaultRealm,
  bindings,
  wgAuthEventSeq,
  onRefreshAccount,
}) => {
  const zh = lang === "zh";
  const [subTab, setSubTab] = useState<FestiveSubTab>("snowflakes");
  const [snapshot, setSnapshot] = useState<FestiveSnapshotResponse | null>(null);
  const [authorizations, setAuthorizations] = useState<WgAuthorizationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshWarning, setRefreshWarning] = useState<string | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  const [state, setState] = useState<PersistedFestiveState>(DEFAULT_PERSISTED_STATE);
  const activeKeyRef = useRef<string | null>(null);
  const snapshotRef = useRef<FestiveSnapshotResponse | null>(null);
  snapshotRef.current = snapshot;
  const captureRef = useRef<HTMLDivElement | null>(null);
  const reqIdRef = useRef(0);

  const loadData = useCallback(async (forceRefresh = false, targetRealm?: Realm, targetAid?: number) => {
    const reqId = ++reqIdRef.current;
    setLoading(true);
    setError(null);
    setRefreshWarning(null);
    try {
      const qs = new URLSearchParams();
      if (forceRefresh) qs.set("refresh", "true");
      if (targetRealm && targetAid) {
        qs.set("realm", targetRealm);
        qs.set("account_id", String(targetAid));
      }
      const [snapRes, authRes] = await Promise.all([
        apiRequest<FestiveSnapshotResponse>("GET", `/api/v1/festive/snapshot${qs.toString() ? `?${qs}` : ""}`),
        apiRequest<{ enabled: boolean; accounts: WgAuthorizationItem[] }>("GET", "/api/v1/wg-auth/accounts"),
      ]);
      if (reqId !== reqIdRef.current) return;

      if (authRes.ok && authRes.body?.accounts) {
        setAuthorizations(authRes.body.accounts);
      }
      if (!snapRes.ok) {
        const detail = (snapRes.body as any)?.detail || `Error ${snapRes.status}`;
        if (snapshotRef.current && (snapRes.status === 429 || forceRefresh)) {
          setRefreshWarning(
            detail === "port_refresh_cooldown"
              ? zh
                ? "港口同步冷却中（每 60 秒 1 次），已保留当前快照。"
                : "Port refresh cooldown (1 per 60s); keeping current snapshot."
              : String(detail)
          );
        } else {
          setError(String(detail));
          setSnapshot(null);
        }
      } else {
        const s = snapRes.body;
        setSnapshot(s);
        const key = storageKeyFor(s.target.realm, s.target.account_id, s.season.season_id);
        if (activeKeyRef.current !== key) {
          activeKeyRef.current = key;
          setState(loadPersistedState(key));
        }
      }
    } catch (e: any) {
      if (reqId !== reqIdRef.current) return;
      const msg = e?.message || String(e);
      if (snapshotRef.current) {
        setRefreshWarning(msg);
      } else {
        setError(msg);
      }
    } finally {
      if (reqId === reqIdRef.current) setLoading(false);
    }
  }, [zh]);

  useEffect(() => {
    void loadData(false);
  }, [loadData, wgAuthEventSeq]);

  const updateState = useCallback((patch: Partial<PersistedFestiveState>) => {
    setState((prev) => {
      const next = { ...prev, ...patch };
      if (activeKeyRef.current) {
        try {
          window.localStorage.setItem(activeKeyRef.current, JSON.stringify(next));
        } catch {
          /* ignore storage quota errors */
        }
      }
      return next;
    });
  }, []);

  async function handleExportPng() {
    if (!captureRef.current || !snapshot || exporting) return;
    setExporting(true);
    try {
      const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg-app").trim() || "#0f172a";
      const blob = await domToBlob(captureRef.current, {
        scale: 2,
        backgroundColor: bg,
        fetch: {
          placeholderImage: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
        },
      });
      if (!blob) throw new Error("empty_blob");
      let copied = false;
      if (navigator.clipboard && "ClipboardItem" in window) {
        try {
          await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
          copied = true;
        } catch {
          copied = false;
        }
      }
      if (copied) {
        setExportNotice(zh ? "已复制高清图片到剪贴板" : "Copied PNG to clipboard");
      } else {
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `festive_${subTab}_${snapshot.target.nickname}.png`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
        setExportNotice(zh ? "已下载高清 PNG 图片" : "Downloaded PNG image");
      }
      setTimeout(() => setExportNotice(null), 2500);
    } catch {
      setExportNotice(zh ? "导出失败" : "Export failed");
      setTimeout(() => setExportNotice(null), 2500);
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-4">
      {/* Shared Header */}
      <div className="card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-[var(--accent-soft)] text-[var(--accent-text)] flex items-center justify-center shrink-0">
              <Snowflake className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="font-bold text-base truncate">
                {snapshot ? (zh ? snapshot.season.title_zh : snapshot.season.title_en) : zh ? "扫雪与圣诞船池" : "Festive Snowflakes & Santa Pool"}
              </div>
              {snapshot && (
                <div className="text-xs text-[var(--text-muted)] tnum truncate">
                  {snapshot.target.clan_tag ? `[${snapshot.target.clan_tag}] ` : ""}
                  {snapshot.target.nickname} · {snapshot.target.realm.toUpperCase()} · AID {snapshot.target.account_id}
                </div>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {bindings.length > 1 && snapshot && (
              <select
                value={`${snapshot.target.realm}:${snapshot.target.account_id}`}
                onChange={(e) => {
                  const [r, aid] = e.target.value.split(":");
                  void loadData(false, r as Realm, Number(aid));
                }}
                className="field text-xs py-1"
              >
                {bindings.map((b) => (
                  <option key={b.id} value={`${b.realm}:${b.account_id}`}>
                    {b.nickname} ({b.realm.toUpperCase()})
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              onClick={() => setAuthModalOpen(true)}
              className={`btn text-xs flex items-center gap-1.5 ${
                snapshot?.target.mode === "authorized" && !snapshot.target.stale
                  ? "text-[var(--friendly)]"
                  : "text-amber-500"
              }`}
            >
              {snapshot?.target.mode === "authorized" ? (
                <CheckCircle2 className="w-3.5 h-3.5" />
              ) : (
                <ShieldCheck className="w-3.5 h-3.5" />
              )}
              {snapshot?.target.mode === "authorized"
                ? snapshot.target.stale
                  ? zh
                    ? "缓存快照 · 需重新授权"
                    : "Stale Snapshot · Re-Auth"
                  : zh
                    ? "已授权港口 · 永久保活"
                    : "Port Verified · Keep-Alive"
                : zh
                  ? "未授权估算 · 点击授权港口"
                  : "Estimate Mode · Authorize Port"}
            </button>

            <button
              type="button"
              disabled={loading}
              onClick={() =>
                void loadData(true, snapshot?.target.realm, snapshot?.target.account_id)
              }
              className="btn text-xs flex items-center gap-1"
              title={zh ? "同步最新港口数据" : "Sync Port"}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              {zh ? "同步港口" : "Sync Port"}
            </button>

            <button
              type="button"
              disabled={!snapshot || loading || exporting}
              onClick={() => void handleExportPng()}
              className="btn text-xs flex items-center gap-1"
            >
              <Camera className="w-3.5 h-3.5" />
              {exportNotice || (zh ? "复制图片" : "Copy PNG")}
            </button>
          </div>
        </div>

        {/* 4-Tab Switcher */}
        <div className="segmented w-full grid grid-cols-4 text-xs">
          <button type="button" aria-pressed={subTab === "snowflakes"} onClick={() => setSubTab("snowflakes")} className={subTab === "snowflakes" ? "active" : ""}>
            <Snowflake className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "圣诞扫雪" : "Snowflakes"}
          </button>
          <button type="button" aria-pressed={subTab === "pool"} onClick={() => setSubTab("pool")} className={subTab === "pool" ? "active" : ""}>
            <Ship className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "圣诞船池" : "Ship Pool"}
            {snapshot && (
              <span className="ml-1 opacity-75 tnum">
                ({snapshot.santa_pool.owned_ships}/{snapshot.santa_pool.total_ships})
              </span>
            )}
          </button>
          <button type="button" aria-pressed={subTab === "simulator"} onClick={() => setSubTab("simulator")} className={subTab === "simulator" ? "active" : ""}>
            <Gift className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "开箱模拟" : "Box Simulator"}
          </button>
          <button type="button" aria-pressed={subTab === "planner"} onClick={() => setSubTab("planner")} className={subTab === "planner" ? "active" : ""}>
            <Compass className="w-3.5 h-3.5 inline mr-1" />
            {zh ? "最优买船方案" : "Smart Planner"}
          </button>
        </div>
      </div>

      {/* Edge-State Banners */}
      {snapshot?.target.mode === "approximate" && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0" />
            <span>
              {snapshot.target.hidden_profile
                ? zh
                  ? "该账号隐藏了公开战绩；点击右侧授权本人 Wargaming 账号即可读取完整隐藏港口！"
                  : "Public stats are hidden for this profile. Authorize your Wargaming account to read your exact private port."
                : zh
                  ? "当前为公开战绩估算模式（缺少 0 场港口船且包含已售船只；达布隆需手动输入）。"
                  : "Unauthenticated Estimate Mode (missing 0-battle port ships and may include sold ships; Doubloons must be entered manually)."}
            </span>
          </div>
          <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-[11px] py-1 px-2.5">
            {zh ? "立即授权精确港口" : "Authorize Exact Port"}
          </button>
        </div>
      )}

      {snapshot?.target.stale && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-xs flex items-center justify-between gap-2">
          <span>
            {zh
              ? "当前展示为上次缓存的加密港口快照（WG 授权已失效或上游暂时不可用），重新授权即可恢复实时同步。"
              : "Showing preserved encrypted port snapshot (WG auth expired or temporarily unreachable). Re-authorize to resume live sync."}
          </span>
          <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-[11px] py-1 px-2.5">
            {zh ? "重新授权" : "Re-authorize"}
          </button>
        </div>
      )}

      {refreshWarning && (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-2 text-xs flex items-center justify-between gap-2">
          <span>{refreshWarning}</span>
          <button type="button" onClick={() => setRefreshWarning(null)} className="btn text-[11px] py-0.5 px-2">
            {zh ? "关闭" : "Dismiss"}
          </button>
        </div>
      )}

      {/* Body */}
      <div ref={captureRef}>
        {loading && !snapshot ? (
          <div className="card p-10 flex items-center justify-center gap-2 text-xs text-[var(--text-muted)]">
            <Loader2 className="w-4 h-4 animate-spin" />
            {zh ? "正在加载港口与圣诞船池..." : "Loading port & Santa ship pool..."}
          </div>
        ) : error && !snapshot ? (
          <div className="card p-8 text-center space-y-3 text-xs">
            <div className="text-[var(--danger)] font-semibold">{error}</div>
            <p className="text-[var(--text-muted)]">
              {error === "no_bound_wows_account"
                ? zh
                  ? "请先在「账号设置」绑定战舰世界角色，或直接点击上方「授权港口」。"
                  : "Bind a WoWS account in Settings or click Authorize Port above."
                : zh
                  ? "请稍后重试。"
                  : "Please try again."}
            </p>
            <button type="button" onClick={() => setAuthModalOpen(true)} className="btn btn-primary text-xs">
              {zh ? "直接授权 Wargaming 账号" : "Authorize Wargaming Account"}
            </button>
          </div>
        ) : (
          snapshot && (
            <>
              {subTab === "snowflakes" && (
                <SnowflakesTab
                  lang={lang}
                  snapshot={snapshot}
                  clanCoalPct={state.clanCoalPct}
                  clanSteelPct={state.clanSteelPct}
                  onChangeClanCoal={(p) => updateState({ clanCoalPct: p })}
                  onChangeClanSteel={(p) => updateState({ clanSteelPct: p })}
                  onSendTokensToSimulator={(megas, gifts) => {
                    updateState({
                      boxCounts: {
                        ...state.boxCounts,
                        santas_mega_gift: megas,
                        santas_gift: gifts,
                      },
                    });
                    setSubTab("simulator");
                  }}
                />
              )}
              {subTab === "pool" && (
                <SantaPoolTab
                  lang={lang}
                  snapshot={snapshot}
                  whatIfOwnedIds={state.whatIfOwnedIds}
                  wishlistIds={state.wishlistIds}
                  onToggleWhatIf={(sid) => {
                    const exists = state.whatIfOwnedIds.includes(sid);
                    updateState({
                      whatIfOwnedIds: exists
                        ? state.whatIfOwnedIds.filter((x) => x !== sid)
                        : [...state.whatIfOwnedIds, sid],
                    });
                  }}
                  onToggleWishlist={(sid) => {
                    const exists = state.wishlistIds.includes(sid);
                    updateState({
                      wishlistIds: exists
                        ? state.wishlistIds.filter((x) => x !== sid)
                        : [...state.wishlistIds, sid],
                    });
                  }}
                  onResetWhatIf={() => updateState({ whatIfOwnedIds: [] })}
                  onClearWishlist={() => updateState({ wishlistIds: [] })}
                />
              )}
              {subTab === "simulator" && (
                <BoxSimulatorTab
                  lang={lang}
                  currency={currency}
                  onChangeCurrency={onChangeCurrency}
                  snapshot={snapshot}
                  state={state}
                  onUpdateState={updateState}
                />
              )}
              {subTab === "planner" && (
                <SmartPlannerTab
                  lang={lang}
                  currency={currency}
                  onChangeCurrency={onChangeCurrency}
                  snapshot={snapshot}
                  state={state}
                  onUpdateState={updateState}
                  onApplyScrubbedToWhatIf={(ids) => {
                    const merged = Array.from(new Set([...state.whatIfOwnedIds, ...ids]));
                    updateState({ whatIfOwnedIds: merged });
                    setSubTab("pool");
                  }}
                />
              )}
            </>
          )
        )}
      </div>

      <WgAuthModal
        open={authModalOpen}
        lang={lang}
        defaultRealm={snapshot?.target.realm || defaultRealm}
        authorizations={authorizations}
        onClose={() => setAuthModalOpen(false)}
        onAuthorized={async () => {
          if (onRefreshAccount) await onRefreshAccount();
          await loadData(false);
        }}
        onSyncPort={async (r, aid) => {
          await loadData(true, r, aid);
          setAuthModalOpen(false);
        }}
      />
    </div>
  );
};
