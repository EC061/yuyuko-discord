import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Ban,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  LayoutDashboard,
  UserSearch,
  Gauge,
  Copy,
  Hourglass,
  KeyRound,
  Laptop,
  Loader2,
  LogOut,
  Mail,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Ticket,
  Trash2,
  UserCheck,
  UserX,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { apiRequest, type ApiEnvelope } from "../lib/bridge";
import { AdminOverview } from "./admin/AdminOverview";
import { AdminPlayers } from "./admin/AdminPlayers";
import { AdminCalibration } from "./admin/AdminCalibration";
import type {
  AdminAccountItem,
  AdminAccountsResponse,
  AdminAuditLogItem,
  AdminInviteItem,
  AdminStatsSummary,
  AppAccount,
  Lang,
} from "../types";

interface Props {
  lang: Lang;
  account: AppAccount;
  onRefreshAccount: () => Promise<void>;
  /** Called when the server says we're no longer an admin (HTTP 403 admin_required). */
  onForbidden: () => void | Promise<void>;
  onLog?: (message: string) => void;
}

type SubTab = "overview" | "players" | "calibration" | "users" | "invites" | "audit";
const SUB_TABS: SubTab[] = ["overview", "players", "calibration", "users", "invites", "audit"];
type StatusFilter = "all" | "pending" | "approved" | "banned";
type AuthFilter = "all" | "discord" | "email";
type TtlPreset = "24" | "168" | "720" | "never";

const PAGE_SIZE = 20;
/** 403s that mean "you can't do that to this target", not "you aren't an admin". */
const TARGET_GUARD_DETAILS = new Set(["cannot_modify_admin", "cannot_modify_self"]);

function toMs(ts: number | null | undefined): number | null {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) return null;
  return ts > 1e12 ? ts : ts * 1000;
}

function fmtDateTime(ts: number | null | undefined): string {
  const ms = toMs(ts);
  return ms === null ? "—" : new Date(ms).toLocaleString();
}

function fmtRelative(ts: number | null | undefined, zh: boolean): string {
  const ms = toMs(ts);
  if (ms === null) return "—";
  const diff = ms - Date.now();
  const abs = Math.abs(diff);
  const units: Array<[number, string, string]> = [
    [86_400_000, "天", "d"],
    [3_600_000, "小时", "h"],
    [60_000, "分钟", "m"],
  ];
  for (const [size, zhU, enU] of units) {
    if (abs >= size) {
      const n = Math.round(abs / size);
      if (zh) return diff < 0 ? `${n} ${zhU}前` : `${n} ${zhU}后`;
      return diff < 0 ? `${n}${enU} ago` : `in ${n}${enU}`;
    }
  }
  return zh ? "刚刚" : "just now";
}

function errorDetail(body: any, status: number, zh: boolean): string {
  const d = body?.detail;
  if (status === 404 && d === "Not Found") {
    return zh
      ? "当前连接的后端版本过旧，不支持此管理接口（请升级并部署最新后端）。"
      : "The connected backend does not support this Admin Console endpoint yet. Deploy the latest backend.";
  }
  if (typeof d === "string" && d) return d;
  if (Array.isArray(d) && typeof d[0]?.msg === "string") return d[0].msg;
  return `HTTP ${status}`;
}

function resolveInviteStatus(inv: AdminInviteItem): AdminInviteItem["status"] {
  if (inv.status === "active" || inv.status === "revoked" || inv.status === "expired" || inv.status === "exhausted") {
    return inv.status;
  }
  if (inv.revoked_at) return "revoked";
  const expMs = toMs(inv.expires_at);
  if (expMs !== null && expMs <= Date.now()) return "expired";
  if (typeof inv.max_uses === "number" && inv.max_uses > 0 && inv.uses_count >= inv.max_uses) return "exhausted";
  return "active";
}

const GUARD_TEXT: Record<string, { zh: string; en: string }> = {
  cannot_modify_admin: {
    zh: "该账号是管理员（ADMIN_USER_IDS 保护），无法执行此操作。",
    en: "That account is an admin (protected by ADMIN_USER_IDS); this action isn't allowed.",
  },
  cannot_modify_self: { zh: "不能对自己的账号执行此操作。", en: "You can't do that to your own account." },
};

function toneStyle(tone: "success" | "warning" | "danger" | "accent" | "muted"): React.CSSProperties {
  if (tone === "accent") return { color: "var(--accent-text)", background: "var(--accent-soft)" };
  if (tone === "muted")
    return { color: "var(--text-muted)", background: "var(--bg-subtle)", borderColor: "var(--border-color)" };
  return {
    color: `var(--${tone})`,
    background: `color-mix(in srgb, var(--${tone}) 13%, transparent)`,
    borderColor: `color-mix(in srgb, var(--${tone}) 28%, transparent)`,
  };
}

const Chip: React.FC<{ tone: Parameters<typeof toneStyle>[0]; children: React.ReactNode; title?: string }> = ({
  tone,
  children,
  title,
}) => (
  <span className="chip !h-[18px] !px-1.5 !font-semibold" style={toneStyle(tone)} title={title}>
    {children}
  </span>
);

interface ConfirmState {
  title: string;
  body: React.ReactNode;
  confirmLabel: string;
  danger?: boolean;
  onConfirm: () => Promise<void>;
  secondary?: { label: string; onClick: () => Promise<void> };
}

export const AdminView: React.FC<Props> = ({ lang, account, onRefreshAccount, onForbidden, onLog }) => {
  const zh = lang === "zh";
  const [sub, setSub] = useState<SubTab>("overview");
  const [visited, setVisited] = useState<Set<SubTab>>(() => new Set<SubTab>(["overview"]));
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [playersNonce, setPlayersNonce] = useState(0);
  const [calibNonce, setCalibNonce] = useState(0);
  const [selectedPlayer, setSelectedPlayer] = useState<{ account_id: string; label: string } | null>(null);
  // Global player filter: scopes Overview, Players, Rating calibration, Users & Auth and Audit Log. Persisted per admin
  // (account id only — the label, which may be an email, is fetched again on restore).
  const filterKey = `yuyuko.admin.playerFilter.${account.id}`;
  const [playerFilter, setPlayerFilterState] = useState<{ account_id: string; label: string } | null>(() => {
    try {
      const raw = window.localStorage.getItem(`yuyuko.admin.playerFilter.${account.id}`);
      const v = raw ? JSON.parse(raw) : null;
      return v && typeof v.account_id === "string" ? { account_id: v.account_id, label: v.account_id } : null;
    } catch {
      return null;
    }
  });
  const filterId = playerFilter?.account_id ?? null;
  const playerFilterRef = useRef(playerFilter);
  playerFilterRef.current = playerFilter;
  const [filterAnnounce, setFilterAnnounce] = useState("");
  const setPlayerFilter = useCallback(
    (f: { account_id: string; label: string } | null) => {
      const prevId = playerFilterRef.current?.account_id ?? null;
      playerFilterRef.current = f;
      setPlayerFilterState(f);
      if (f) setSelectedPlayer(f);
      if ((f?.account_id ?? null) !== prevId) {
        setOffset(0); // Users back to page 1 in the same commit as the new filter
        setFilterAnnounce(f ? (zh ? `已筛选：${f.label}` : `Filtered to ${f.label}`) : zh ? "已清除玩家筛选" : "Player filter cleared");
      }
      try {
        if (f) window.localStorage.setItem(filterKey, JSON.stringify({ account_id: f.account_id }));
        else window.localStorage.removeItem(filterKey);
      } catch {
        // storage unavailable: the filter just won't persist
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- setOffset is a stable state setter declared below
    [filterKey, zh]
  );
  const tabRefs = useRef<Partial<Record<SubTab, HTMLButtonElement | null>>>({});
  const selectTab = useCallback((id: SubTab, focus = false) => {
    setSub(id);
    setVisited((v) => (v.has(id) ? v : new Set(v).add(id)));
    if (focus) tabRefs.current[id]?.focus();
  }, []);
  const [stats, setStats] = useState<AdminStatsSummary | null>(null);
  const [notice, setNotice] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const forbiddenRef = useRef(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // ---------- API helper with 403 handling ----------
  const call = useCallback(
    async <T,>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, body?: unknown): Promise<ApiEnvelope<T> | null> => {
      let res: ApiEnvelope<T>;
      try {
        res = await apiRequest<T>(method, path, body);
      } catch (e: any) {
        if (mountedRef.current) setNotice({ kind: "error", text: String(e?.message ?? e) });
        return null;
      }
      if (res.status === 403) {
        const detail = (res.body as any)?.detail;
        if (typeof detail === "string" && TARGET_GUARD_DETAILS.has(detail)) {
          const t = GUARD_TEXT[detail];
          if (mountedRef.current) setNotice({ kind: "error", text: zh ? t.zh : t.en });
          return null;
        }
        if (!forbiddenRef.current) {
          forbiddenRef.current = true;
          await onRefreshAccount().catch(() => {});
          await onForbidden();
        }
        return null;
      }
      return res;
    },
    [onForbidden, onRefreshAccount, zh]
  );

  // ---------- Users ----------
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [authFilter, setAuthFilter] = useState<AuthFilter>("all");
  const [offset, setOffset] = useState(0);
  const [accounts, setAccounts] = useState<AdminAccountItem[]>([]);
  const [total, setTotal] = useState(0);
  const [usersLoading, setUsersLoading] = useState(false);
  const [usersLoaded, setUsersLoaded] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set());
  const usersReqRef = useRef(0);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  // A filter (incl. one restored at mount) also selects that player in the Players tab.
  useEffect(() => {
    if (playerFilter) setSelectedPlayer((cur) => (cur?.account_id === playerFilter.account_id ? cur : playerFilter));
  }, [playerFilter]);

  // A restored filter only has an id: refresh its label, and drop it if the account is gone.
  const restoredCheckedRef = useRef(false);
  useEffect(() => {
    if (restoredCheckedRef.current || !playerFilter) return;
    restoredCheckedRef.current = true;
    const target = playerFilter.account_id;
    void (async () => {
      const res = await call<{ account_id: string; label: string }>(
        "GET",
        `/api/v1/admin/players/${encodeURIComponent(target)}/summary`
      );
      // The user may have changed or cleared the filter meanwhile: only touch it if it's still `target`.
      if (!mountedRef.current || !res || playerFilterRef.current?.account_id !== target) return;
      if (res.status === 404) {
        setPlayerFilter(null);
        setNotice({ kind: "error", text: zh ? "已保存的玩家筛选对应账号不存在，已清除。" : "The saved player filter's account no longer exists; cleared." });
      } else if (res.ok && res.body?.label) {
        const label = res.body.label;
        setPlayerFilterState((cur) => (cur?.account_id === target ? { ...cur, label } : cur));
        setSelectedPlayer((cur) => (cur?.account_id === target ? { ...cur, label } : cur));
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, for the filter restored at mount
  }, []);

  const loadUsers = useCallback(async () => {
    const id = ++usersReqRef.current;
    setUsersLoading(true);
    try {
      const qs = new URLSearchParams({
        status: statusFilter,
        auth_type: authFilter,
        limit: String(PAGE_SIZE),
        offset: String(offset),
      });
      if (search) qs.set("search", search);
      if (filterId) qs.set("account_id", filterId);
      const res = await call<AdminAccountsResponse>("GET", `/api/v1/admin/accounts?${qs.toString()}`);
      if (id !== usersReqRef.current || !mountedRef.current || !res) return;
      if (res.ok) {
        const list = Array.isArray(res.body?.accounts) ? res.body.accounts : [];
        const nextTotal = typeof res.body?.total === "number" ? res.body.total : 0;
        if (list.length === 0 && offset > 0) {
          const clamped = Math.max(0, Math.floor((Math.max(1, nextTotal) - 1) / PAGE_SIZE) * PAGE_SIZE);
          if (clamped !== offset) {
            setOffset(clamped);
            return;
          }
        }
        setAccounts(list);
        setTotal(nextTotal);
        if (res.body?.stats) setStats(res.body.stats);
        setUsersLoaded(true);
      } else {
        setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
      }
    } finally {
      if (id === usersReqRef.current && mountedRef.current) setUsersLoading(false);
    }
  }, [authFilter, call, offset, search, statusFilter, filterId]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  function markBusy(id: string, on: boolean) {
    setBusyIds((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function runAction(
    targetId: string,
    method: "POST" | "DELETE",
    path: string,
    body: unknown,
    success: string,
    logLine?: string
  ): Promise<boolean> {
    markBusy(targetId, true);
    try {
      const res = await call<any>(method, path, body);
      if (!res || !mountedRef.current) return false;
      if (!res.ok) {
        setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
        return false;
      }
      setNotice({ kind: "success", text: success });
      if (logLine) onLog?.(logLine);
      await loadUsers();
      return true;
    } finally {
      if (mountedRef.current) markBusy(targetId, false);
    }
  }

  const who = (a: AdminAccountItem) => a.display_name || a.email || a.discord_username || a.id;

  function setApproval(a: AdminAccountItem, approved: boolean) {
    void runAction(
      a.id,
      "POST",
      `/api/v1/admin/accounts/${encodeURIComponent(a.id)}/approve`,
      { approved },
      approved ? (zh ? `已通过 ${who(a)}` : `Approved ${who(a)}`) : zh ? `已撤销 ${who(a)} 的审批` : `Unapproved ${who(a)}`,
      `🛡️ admin: ${approved ? "approve" : "unapprove"} ${who(a)}`
    );
  }

  function setActive(a: AdminAccountItem, active: boolean) {
    const doIt = async () => {
      await runAction(
        a.id,
        "POST",
        `/api/v1/admin/accounts/${encodeURIComponent(a.id)}/active`,
        { active },
        active ? (zh ? `已解封 ${who(a)}` : `Unbanned ${who(a)}`) : zh ? `已封禁 ${who(a)}` : `Banned ${who(a)}`,
        `🛡️ admin: ${active ? "unban" : "ban"} ${who(a)}`
      );
    };
    if (active) {
      void doIt();
      return;
    }
    setConfirm({
      title: zh ? `封禁 ${who(a)}？` : `Ban ${who(a)}?`,
      body: zh
        ? "封禁会立即注销该用户所有设备，并永久阻止其再次登录，直到你解封为止。账号数据会保留。"
        : "Banning signs this user out everywhere and permanently blocks login until you unban them. Their data is kept.",
      confirmLabel: zh ? "确认封禁" : "Ban User",
      danger: true,
      onConfirm: doIt,
    });
  }

  function revokeAll(a: AdminAccountItem) {
    const self = a.id === account.id;
    setConfirm({
      title: zh ? `强制注销 ${who(a)} 的所有设备？` : `Sign ${who(a)} out everywhere?`,
      body: (
        <div className="space-y-2">
          <p>
            {zh
              ? `将撤销该账号的全部 ${a.active_sessions_count} 个活跃会话，用户需要重新登录。`
              : `Revokes all ${a.active_sessions_count} active session(s); the user must sign in again.`}
          </p>
          {self && (
            <div className="alert alert-danger">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                {zh
                  ? "这是你自己的账号：当前这台设备也会被立即登出。"
                  : "This is your own account — this device will be signed out immediately too."}
              </span>
            </div>
          )}
        </div>
      ),
      confirmLabel: zh ? "全部注销" : "Sign Out All",
      danger: true,
      onConfirm: async () => {
        await runAction(
          a.id,
          "POST",
          `/api/v1/admin/accounts/${encodeURIComponent(a.id)}/revoke-sessions`,
          undefined,
          zh ? `已注销 ${who(a)} 的所有会话` : `Signed ${who(a)} out everywhere`,
          `🛡️ admin: revoke all sessions ${who(a)}`
        );
      },
    });
  }

  function revokeOne(a: AdminAccountItem, familyId: string, device: string) {
    const self = a.id === account.id;
    const doIt = async () => {
      await runAction(
        a.id,
        "DELETE",
        `/api/v1/admin/accounts/${encodeURIComponent(a.id)}/sessions/${encodeURIComponent(familyId)}`,
        undefined,
        zh ? `已撤销会话：${device}` : `Revoked session: ${device}`,
        `🛡️ admin: revoke session ${device} (${who(a)})`
      );
    };
    if (!self) {
      void doIt();
      return;
    }
    setConfirm({
      title: zh ? "撤销你自己的会话？" : "Revoke your own session?",
      body: zh
        ? "如果这是当前设备的会话，你会被立即登出。"
        : "If this is the session for this device, you'll be signed out immediately.",
      confirmLabel: zh ? "撤销" : "Revoke",
      danger: true,
      onConfirm: doIt,
    });
  }

  function deleteAccount(a: AdminAccountItem) {
    setConfirm({
      title: zh ? `删除账号 ${who(a)}？` : `Delete ${who(a)}?`,
      body: (
        <div className="space-y-2.5">
          <p>
            {zh
              ? "将删除此桌面端账号及其所有会话。此操作无法撤销。"
              : "This deletes the desktop account and all of its sessions. It can't be undone."}
          </p>
          <div className="rounded-lg border border-[var(--border-color)] bg-[var(--bg-subtle)] p-3 space-y-1.5 text-[12px]">
            <div className="flex gap-2">
              <Ban className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--warning)]" />
              <span>
                <b>{zh ? "封禁" : "Ban"}</b>
                {zh ? "：永久阻止登录，保留账号，可随时解封。" : ": permanently blocks login, keeps the account, reversible."}
              </span>
            </div>
            <div className="flex gap-2">
              <Trash2 className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--danger)]" />
              <span>
                <b>{zh ? "删除" : "Delete"}</b>
                {a.discord_linked
                  ? zh
                    ? "：移除桌面端账号；Discord Bot 的绑定数据会保留。工会成员之后仍可通过 Discord 登录重新创建账号。"
                    : ": removes the desktop account; Discord bot bindings are preserved. Guild members can recreate an account by signing in with Discord."
                  : zh
                    ? "：永久移除此邮箱账号及其桌面端绑定与偏好设置。"
                    : ": permanently removes this email-only account along with its desktop bindings and preferences."}
              </span>
            </div>
          </div>
          <p className="text-[var(--text-muted)]">
            {zh ? "如果想彻底阻止此人使用，请选择封禁。" : "To keep this person out for good, ban instead."}
          </p>
        </div>
      ),
      confirmLabel: zh ? "永久删除" : "Delete Account",
      danger: true,
      secondary: a.is_active
        ? {
            label: zh ? "改为封禁" : "Ban Instead",
            onClick: async () => {
              await runAction(
                a.id,
                "POST",
                `/api/v1/admin/accounts/${encodeURIComponent(a.id)}/active`,
                { active: false },
                zh ? `已封禁 ${who(a)}` : `Banned ${who(a)}`,
                `🛡️ admin: ban ${who(a)}`
              );
            },
          }
        : undefined,
      onConfirm: async () => {
        const ok = await runAction(
          a.id,
          "DELETE",
          `/api/v1/admin/accounts/${encodeURIComponent(a.id)}`,
          undefined,
          zh ? `已删除 ${who(a)}` : `Deleted ${who(a)}`,
          `🛡️ admin: delete account ${who(a)}`
        );
        if (ok) setExpanded((prev) => {
          const next = new Set(prev);
          next.delete(a.id);
          return next;
        });
      },
    });
  }

  // ---------- Invites ----------
  const [invites, setInvites] = useState<AdminInviteItem[]>([]);
  const [invitesLoading, setInvitesLoading] = useState(false);
  const [maxUsesInput, setMaxUsesInput] = useState("5");
  const [ttlPreset, setTtlPreset] = useState<TtlPreset>("168");
  const [creatingInvite, setCreatingInvite] = useState(false);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const [newestCode, setNewestCode] = useState<string | null>(null);

  const invitesReqRef = useRef(0);
  const loadInvites = useCallback(async () => {
    const id = ++invitesReqRef.current;
    setInvitesLoading(true);
    try {
      const res = await call<{ invites: AdminInviteItem[] }>("GET", "/api/v1/admin/invites?limit=200");
      if (id !== invitesReqRef.current || !res || !mountedRef.current) return;
      if (res.ok) setInvites(Array.isArray(res.body?.invites) ? res.body.invites : []);
      else setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
    } finally {
      if (id === invitesReqRef.current && mountedRef.current) setInvitesLoading(false);
    }
  }, [call]);

  const maxUsesValue = Number(maxUsesInput);
  const maxUsesValid = Number.isInteger(maxUsesValue) && maxUsesValue >= 1 && maxUsesValue <= 100;

  async function createInvite() {
    if (!maxUsesValid) return;
    setCreatingInvite(true);
    try {
      const res = await call<{ invite: AdminInviteItem }>("POST", "/api/v1/admin/invites", {
        max_uses: maxUsesValue,
        ttl_hours: ttlPreset === "never" ? null : Number(ttlPreset),
      });
      if (!res || !mountedRef.current) return;
      if (!res.ok) {
        setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
        return;
      }
      const code = res.body?.invite?.code;
      const prefix = code ? `${code.slice(0, 4)}…` : "";
      if (code) {
        setNewestCode(code);
        onLog?.(`🎟️ admin: created invite ${prefix}`);
      }
      setNotice({ kind: "success", text: zh ? `已生成邀请码 ${prefix}` : `Invite ${prefix} created` });
      await Promise.all([loadInvites(), loadUsers()]);
    } finally {
      if (mountedRef.current) setCreatingInvite(false);
    }
  }

  async function copyCode(code: string) {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedCode(code);
      window.setTimeout(() => {
        if (mountedRef.current) setCopiedCode((c) => (c === code ? null : c));
      }, 1600);
    } catch {
      setNotice({ kind: "error", text: zh ? "复制失败，请手动选择邀请码。" : "Copy failed; select the code manually." });
    }
  }

  async function inviteAction(code: string, kind: "revoke" | "delete") {
    const res = await call<any>(
      kind === "revoke" ? "POST" : "DELETE",
      kind === "revoke"
        ? `/api/v1/admin/invites/${encodeURIComponent(code)}/revoke`
        : `/api/v1/admin/invites/${encodeURIComponent(code)}`
    );
    if (!res || !mountedRef.current) return;
    if (!res.ok) {
      setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
      return;
    }
    const prefix = `${code.slice(0, 4)}…`;
    onLog?.(`🎟️ admin: ${kind} invite ${prefix}`);
    setNotice({
      kind: "success",
      text:
        kind === "revoke" ? (zh ? `已作废邀请码 ${prefix}` : `Revoked ${prefix}`) : zh ? `已删除邀请码 ${prefix}` : `Deleted ${prefix}`,
    });
    await Promise.all([loadInvites(), loadUsers()]);
  }

  // ---------- Audit ----------
  const [audit, setAudit] = useState<AdminAuditLogItem[]>([]);
  const [auditLoading, setAuditLoading] = useState(false);
  const auditReqRef = useRef(0);
  const loadAudit = useCallback(async () => {
    const id = ++auditReqRef.current;
    setAuditLoading(true);
    try {
      const qs = new URLSearchParams({ limit: "100" });
      if (filterId) qs.set("account_id", filterId);
      const res = await call<{ logs: AdminAuditLogItem[] }>("GET", `/api/v1/admin/audit?${qs.toString()}`);
      if (id !== auditReqRef.current || !res || !mountedRef.current) return;
      if (res.ok) setAudit(Array.isArray(res.body?.logs) ? res.body.logs : []);
      else setNotice({ kind: "error", text: errorDetail(res.body, res.status, zh) });
    } finally {
      if (id === auditReqRef.current && mountedRef.current) setAuditLoading(false);
    }
  }, [call, filterId]);

  useEffect(() => {
    if (sub === "invites") void loadInvites();
    else if (sub === "audit") void loadAudit();
  }, [sub, loadInvites, loadAudit]);

  function refreshAll() {
    setNotice(null);
    if (sub === "overview") setRefreshNonce((n) => n + 1);
    if (sub === "players") setPlayersNonce((n) => n + 1);
    if (sub === "calibration") setCalibNonce((n) => n + 1);
    void loadUsers();
    if (sub === "invites") void loadInvites();
    if (sub === "audit") void loadAudit();
  }

  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const page = Math.floor(offset / PAGE_SIZE) + 1;

  const kpis = useMemo(
    () => [
      { label: zh ? "用户总数" : "Total Users", value: stats?.total_accounts, icon: <Users className="w-4 h-4" />, tone: "accent" as const },
      { label: zh ? "待审批" : "Pending Approval", value: stats?.pending_accounts, icon: <Hourglass className="w-4 h-4" />, tone: "warning" as const },
      { label: zh ? "已封禁" : "Banned", value: stats?.banned_accounts, icon: <Ban className="w-4 h-4" />, tone: "danger" as const },
      { label: zh ? "活跃会话" : "Active Sessions", value: stats?.active_sessions, icon: <Laptop className="w-4 h-4" />, tone: "success" as const },
      { label: zh ? "有效邀请码" : "Active Invites", value: stats?.active_invites, icon: <Ticket className="w-4 h-4" />, tone: "accent" as const },
      {
        label: zh ? "注册模式" : "Registration",
        value: stats ? (stats.registration_mode === "open" ? (zh ? "开放注册" : "Open") : zh ? "工会 / 邀请" : "Guild / Invite") : undefined,
        icon: <KeyRound className="w-4 h-4" />,
        tone: stats?.registration_mode === "open" ? ("warning" as const) : ("success" as const),
      },
    ],
    [stats, zh]
  );

  return (
    <div className="h-full overflow-y-auto">
      <div className="p-5 space-y-4 max-w-[1200px] mx-auto">
        {/* Header */}
        <div data-tauri-drag-region className="chrome-safe-r flex items-center justify-between gap-3 animate-in">
          <h1 data-tauri-drag-region className="text-[20px] font-semibold tracking-tight leading-tight">
            {zh ? "管理后台" : "Admin Console"}
          </h1>
          {playerFilter && (
            <span
              className="chip chip-neutral inline-flex items-center gap-1.5 mr-auto min-w-0 max-w-[40%]"
              data-testid="admin-player-filter"
              title={playerFilter.label}
            >
              <span className="shrink-0">{zh ? "筛选玩家：" : "Player filter: "}</span>
              <b className="text-[var(--accent-text)] truncate">{playerFilter.label}</b>
              <button
                type="button"
                onClick={() => {
                  setPlayerFilter(null);
                  tabRefs.current[sub]?.focus();
                }}
                className="cursor-pointer opacity-70 hover:opacity-100 p-1 -m-1 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--accent)] shrink-0"
                aria-label={zh ? "清除玩家筛选" : "Clear player filter"}
              >
                <X className="w-3 h-3" />
              </button>
            </span>
          )}
          <span className="sr-only" aria-live="polite">{filterAnnounce}</span>
          <button type="button" className="btn" onClick={refreshAll} disabled={usersLoading}>
            <RefreshCw className={`w-3.5 h-3.5 ${usersLoading ? "animate-spin" : ""}`} />
            {zh ? "刷新" : "Refresh"}
          </button>
        </div>

        {/* KPI cards (account totals — always global, never scoped by tab filters) */}
        <section className="space-y-1.5" aria-labelledby="admin-accounts-global">
        <h2 id="admin-accounts-global" className="m-0 text-[11px] font-normal text-[var(--text-muted)]">
          {zh ? "账户概况（全局）" : "Accounts (global)"}
        </h2>
        <div className="grid grid-cols-3 xl:grid-cols-6 gap-3">
          {kpis.map((k) => (
            <div key={k.label} className="card p-3.5 flex flex-col gap-1.5 min-w-0">
              <div className="flex items-center justify-between gap-2">
                <span className="meta truncate">{k.label}</span>
                <span className="text-[var(--text-muted)] shrink-0">{k.icon}</span>
              </div>
              <div className={typeof k.value === "string" ? "text-[15px] font-semibold tracking-tight truncate" : "kpi-value"}>
                {k.value === undefined || k.value === null ? (
                  <span className="inline-block w-10 h-5 rounded bg-[var(--bg-subtle)] animate-pulse align-middle" />
                ) : typeof k.value === "number" ? (
                  k.value.toLocaleString()
                ) : (
                  k.value
                )}
              </div>
            </div>
          ))}
        </div>
        </section>

        {notice && (
          <div className={`alert ${notice.kind === "success" ? "alert-success" : "alert-danger"} animate-in`} role="status">
            {notice.kind === "success" ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <AlertCircle className="w-4 h-4 shrink-0" />}
            <span className="flex-1">{notice.text}</span>
            <button type="button" onClick={() => setNotice(null)} className="opacity-70 hover:opacity-100 cursor-pointer" aria-label="Dismiss">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}

        {/* Sub-tabs */}
        <div
          className="flex items-center gap-1 shadow-[inset_0_-1px_0_var(--border-color)] overflow-x-auto overflow-y-hidden"
          role="tablist"
          aria-label={zh ? "管理后台分区" : "Admin sections"}
          onKeyDown={(e) => {
            const i = SUB_TABS.indexOf(sub);
            let next: SubTab | null = null;
            if (e.key === "ArrowRight") next = SUB_TABS[(i + 1) % SUB_TABS.length];
            else if (e.key === "ArrowLeft") next = SUB_TABS[(i - 1 + SUB_TABS.length) % SUB_TABS.length];
            else if (e.key === "Home") next = SUB_TABS[0];
            else if (e.key === "End") next = SUB_TABS[SUB_TABS.length - 1];
            if (next) {
              e.preventDefault();
              selectTab(next, true);
            }
          }}
        >
          {(
            [
              ["overview", zh ? "数据总览" : "Overview", <LayoutDashboard key="i" className="w-3.5 h-3.5" />],
              ["players", zh ? "玩家统计" : "Players", <UserSearch key="i" className="w-3.5 h-3.5" />],
              ["calibration", zh ? "评分校准" : "Rating calibration", <Gauge key="i" className="w-3.5 h-3.5" />],
              ["users", zh ? "用户与认证" : "Users & Auth", <Users key="i" className="w-3.5 h-3.5" />],
              ["invites", zh ? "邀请码管理" : "Invite Codes", <Ticket key="i" className="w-3.5 h-3.5" />],
              ["audit", zh ? "审计日志" : "Audit Log", <ClipboardList key="i" className="w-3.5 h-3.5" />],
            ] as Array<[SubTab, string, React.ReactNode]>
          ).map(([id, label, icon]) => (
            <button
              key={id}
              ref={(el) => {
                tabRefs.current[id] = el;
              }}
              type="button"
              role="tab"
              id={`admin-tab-${id}`}
              aria-controls={sub === id ? `admin-panel-${id}` : undefined}
              aria-selected={sub === id}
              tabIndex={sub === id ? 0 : -1}
              onClick={() => selectTab(id)}
              className={`relative px-3.5 py-2 text-[12.5px] font-semibold flex items-center gap-1.5 cursor-pointer border-b-2 transition-colors whitespace-nowrap ${
                sub === id
                  ? "border-[var(--accent)] text-[var(--accent-text)]"
                  : "border-transparent text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              {icon}
              {label}
            </button>
          ))}
        </div>

        {/* ---------------- Overview (kept mounted once visited) ---------------- */}
        {visited.has("overview") && (
          <div role="tabpanel" id="admin-panel-overview" aria-labelledby="admin-tab-overview" hidden={sub !== "overview"}>
            <AdminOverview lang={lang} call={call} refreshNonce={refreshNonce} accountId={filterId} />
          </div>
        )}

        {visited.has("players") && (
          <div role="tabpanel" id="admin-panel-players" aria-labelledby="admin-tab-players" hidden={sub !== "players"}>
            <AdminPlayers
              lang={lang}
              call={call}
              refreshNonce={playersNonce}
              selectedId={selectedPlayer?.account_id ?? null}
              selectedLabel={selectedPlayer?.label ?? null}
              onSelect={setSelectedPlayer}
              filterId={filterId}
              onFilter={setPlayerFilter}
            />
          </div>
        )}

        {visited.has("calibration") && (
          <div role="tabpanel" id="admin-panel-calibration" aria-labelledby="admin-tab-calibration" hidden={sub !== "calibration"}>
            <AdminCalibration lang={lang} call={call} accountId={filterId} refreshNonce={calibNonce} />
          </div>
        )}

        {/* ---------------- Users & Auth ---------------- */}
        {sub === "users" && (
          <div className="space-y-3" role="tabpanel" id="admin-panel-users" aria-labelledby="admin-tab-users">
            <div className="card p-3 flex flex-wrap items-center gap-2.5">
              <div className="relative flex-1 min-w-[240px]">
                <Search className="w-3.5 h-3.5 text-[var(--text-muted)] absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder={zh ? "搜索显示名 / 邮箱 / Discord 用户名 / Discord ID" : "Search name / email / Discord username / Discord ID"}
                  className="field w-full !pl-8"
                />
              </div>
              <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={zh ? "状态筛选" : "Status filter"}>
                {(
                  [
                    ["all", zh ? "全部" : "All"],
                    ["pending", zh ? "待审批" : "Pending"],
                    ["approved", zh ? "已通过" : "Approved"],
                    ["banned", zh ? "已封禁" : "Banned"],
                  ] as Array<[StatusFilter, string]>
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    className="pill"
                    aria-pressed={statusFilter === id}
                    onClick={() => {
                      setStatusFilter(id);
                      setOffset(0);
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="segmented" role="group" aria-label={zh ? "认证方式" : "Auth method"}>
                {(
                  [
                    ["all", zh ? "全部" : "All"],
                    ["discord", "Discord"],
                    ["email", zh ? "邮箱" : "Email"],
                  ] as Array<[AuthFilter, string]>
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={authFilter === id}
                    onClick={() => {
                      setAuthFilter(id);
                      setOffset(0);
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="card overflow-hidden">
              {!usersLoaded && usersLoading ? (
                <div className="divide-y divide-[var(--border-color)]">
                  {[0, 1, 2, 3].map((i) => (
                    <div key={i} className="h-16 animate-pulse bg-[var(--bg-subtle)]/50" />
                  ))}
                </div>
              ) : accounts.length === 0 ? (
                <div className="empty-state py-12">
                  <div className="empty-state-icon">
                    <Users className="w-5 h-5" />
                  </div>
                  <div className="font-semibold text-[var(--text-secondary)]">
                    {playerFilter
                      ? zh
                        ? `筛选为 ${playerFilter.label} 时没有匹配的用户`
                        : `No users match while filtered to ${playerFilter.label}`
                      : zh
                        ? "没有匹配的用户"
                        : "No matching users"}
                  </div>
                  {(playerFilter || search || statusFilter !== "all" || authFilter !== "all") && (
                    <div className="flex gap-2 justify-center mt-2">
                      {(search || statusFilter !== "all" || authFilter !== "all") && (
                        <button
                          type="button"
                          className="btn"
                          onClick={() => {
                            setSearchInput("");
                            setSearch("");
                            setStatusFilter("all");
                            setAuthFilter("all");
                            setOffset(0);
                          }}
                        >
                          {zh ? "清除搜索与筛选" : "Clear search & filters"}
                        </button>
                      )}
                      {playerFilter && (
                        <button type="button" className="btn" onClick={() => setPlayerFilter(null)}>
                          {zh ? "清除玩家筛选" : "Clear player filter"}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div className={`divide-y divide-[var(--border-color)] transition-opacity ${usersLoading ? "opacity-60" : ""}`}>
                  {accounts.map((a) => {
                    const isSelf = a.id === account.id;
                    const protectedAdmin = a.is_admin;
                    const busy = busyIds.has(a.id);
                    const open = expanded.has(a.id);
                    const sessions = Array.isArray(a.active_sessions) ? a.active_sessions : [];
                    const protectTitle = zh
                      ? "管理员账号受 ADMIN_USER_IDS 保护"
                      : "Admin accounts are protected by ADMIN_USER_IDS";
                    return (
                      <div key={a.id} className="px-4 py-3">
                        <div className="flex items-start gap-3">
                          {a.avatar_url ? (
                            <img src={a.avatar_url} alt="" className="w-9 h-9 rounded-full border border-[var(--border-color)] shrink-0" />
                          ) : (
                            <div className="w-9 h-9 rounded-full bg-[var(--accent-soft)] text-[var(--accent-text)] text-sm font-bold flex items-center justify-center shrink-0">
                              {(a.display_name || "?").slice(0, 1).toUpperCase()}
                            </div>
                          )}
                          <div className="min-w-0 flex-1 space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-[13px] font-semibold truncate">{a.display_name || "—"}</span>
                              {isSelf && <Chip tone="accent">{zh ? "你" : "You"}</Chip>}
                              {a.is_admin && (
                                <Chip tone="accent" title={protectTitle}>
                                  <ShieldCheck className="w-2.5 h-2.5" /> Admin
                                </Chip>
                              )}
                              {!a.is_approved && <Chip tone="warning">{zh ? "待审批" : "Pending"}</Chip>}
                              {!a.is_active && <Chip tone="danger">{zh ? "已封禁" : "Banned"}</Chip>}
                            </div>
                            <div className="flex flex-wrap items-center gap-1.5 text-[11.5px] text-[var(--text-secondary)]">
                              {a.discord_linked || a.discord_user_id ? (
                                <span
                                  className="chip !h-[18px] !px-1.5 !font-medium"
                                  style={{ color: "#5865f2", background: "rgba(88,101,242,0.12)", borderColor: "rgba(88,101,242,0.28)" }}
                                >
                                  Discord @{a.discord_username || "—"}
                                  {a.discord_user_id && <span className="font-mono opacity-75">· {a.discord_user_id}</span>}
                                </span>
                              ) : null}
                              {a.email && (
                                <span className="chip !h-[18px] !px-1.5 !font-medium" style={toneStyle(a.email_verified ? "success" : "muted")}>
                                  <Mail className="w-2.5 h-2.5" />
                                  {a.email} · {a.email_verified ? (zh ? "已验证" : "Verified") : zh ? "未验证" : "Unverified"}
                                </span>
                              )}
                              {(a.bindings || []).map((b) => (
                                <span key={b.id} className="chip !h-[18px] !px-1.5 !font-medium" style={toneStyle("muted")}>
                                  {String(b.realm).toUpperCase()} · {b.nickname}
                                </span>
                              ))}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)] tnum">
                              {zh ? "注册" : "Joined"} {fmtDateTime(a.created_at)} · {zh ? "最近登录" : "Last login"}{" "}
                              {fmtRelative(a.last_login_at, zh)}
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center justify-end gap-1.5 shrink-0 max-w-[360px]">
                            {busy && <Loader2 className="w-3.5 h-3.5 animate-spin text-[var(--text-muted)]" />}
                            {a.is_approved ? (
                              <button
                                type="button"
                                className="btn !py-1 !px-2"
                                disabled={busy || protectedAdmin}
                                title={protectedAdmin ? protectTitle : undefined}
                                onClick={() => setApproval(a, false)}
                              >
                                <UserX className="w-3 h-3" />
                                {zh ? "撤销审批" : "Unapprove"}
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="btn !py-1 !px-2"
                                style={{ background: "var(--success)", color: "#fff", borderColor: "transparent" }}
                                disabled={busy}
                                onClick={() => setApproval(a, true)}
                              >
                                <UserCheck className="w-3 h-3" />
                                {zh ? "通过" : "Approve"}
                              </button>
                            )}
                            <button
                              type="button"
                              className={`btn !py-1 !px-2 ${a.is_active ? "btn-danger" : ""}`}
                              disabled={busy || (a.is_active && protectedAdmin)}
                              title={a.is_active && protectedAdmin ? protectTitle : undefined}
                              onClick={() => setActive(a, !a.is_active)}
                            >
                              <Ban className="w-3 h-3" />
                              {a.is_active ? (zh ? "封禁" : "Ban") : zh ? "解封" : "Unban"}
                            </button>
                            <button
                              type="button"
                              className="btn !py-1 !px-2"
                              aria-expanded={open}
                              onClick={() =>
                                setExpanded((prev) => {
                                  const next = new Set(prev);
                                  if (next.has(a.id)) next.delete(a.id);
                                  else next.add(a.id);
                                  return next;
                                })
                              }
                            >
                              <Laptop className="w-3 h-3" />
                              {zh ? "会话" : "Sessions"} <span className="tnum">{a.active_sessions_count ?? sessions.length}</span>
                              <ChevronDown className={`w-3 h-3 transition-transform ${open ? "rotate-180" : ""}`} />
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger !py-1 !px-2"
                              disabled={busy || protectedAdmin}
                              title={protectedAdmin ? protectTitle : zh ? "删除账号" : "Delete account"}
                              onClick={() => deleteAccount(a)}
                              aria-label={zh ? "删除账号" : "Delete account"}
                            >
                              <Trash2 className="w-3 h-3" />
                            </button>
                          </div>
                        </div>

                        {open && (
                          <div className="mt-3 ml-12 rounded-xl border border-[var(--border-color)] bg-[var(--bg-card)] overflow-hidden animate-in">
                            <div className="card-header !py-1.5">
                              <span className="section-label">{zh ? "活跃会话" : "Active Sessions"}</span>
                              <button
                                type="button"
                                className="btn btn-danger !py-0.5 !px-2 !text-[11px]"
                                disabled={busy || sessions.length === 0}
                                onClick={() => revokeAll(a)}
                              >
                                <LogOut className="w-3 h-3" />
                                {zh ? "强制注销全部" : "Force Sign Out All"}
                              </button>
                            </div>
                            {sessions.length === 0 ? (
                              <div className="px-3 py-3 text-[11.5px] text-[var(--text-muted)]">
                                {zh ? "没有活跃会话" : "No active sessions"}
                              </div>
                            ) : (
                              <table className="w-full text-[11.5px]">
                                <thead className="text-[10.5px] text-[var(--text-muted)]">
                                  <tr>
                                    <th className="text-left font-semibold px-3 py-1.5">{zh ? "设备" : "Device"}</th>
                                    <th className="text-left font-semibold px-3 py-1.5">{zh ? "最近使用" : "Last used"}</th>
                                    <th className="text-left font-semibold px-3 py-1.5">{zh ? "登录于" : "Signed in"}</th>
                                    <th className="text-left font-semibold px-3 py-1.5">{zh ? "过期" : "Expires"}</th>
                                    <th className="px-3 py-1.5" />
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-[var(--border-color)]">
                                  {sessions.map((sess) => (
                                    <tr key={sess.family_id || sess.session_id} className="row-hover">
                                      <td className="px-3 py-1.5 font-medium">
                                        <span className="inline-flex items-center gap-1.5">
                                          <Laptop className="w-3 h-3 text-[var(--text-muted)]" />
                                          {sess.device_name || (zh ? "未知设备" : "Unknown device")}
                                        </span>
                                      </td>
                                      <td className="px-3 py-1.5 tnum" title={fmtDateTime(sess.last_used_at)}>
                                        {fmtRelative(sess.last_used_at, zh)}
                                      </td>
                                      <td className="px-3 py-1.5 tnum text-[var(--text-secondary)]">{fmtDateTime(sess.created_at)}</td>
                                      <td className="px-3 py-1.5 tnum text-[var(--text-secondary)]" title={fmtDateTime(sess.expires_at)}>
                                        {fmtRelative(sess.expires_at, zh)}
                                      </td>
                                      <td className="px-3 py-1.5 text-right">
                                        <button
                                          type="button"
                                          className="btn btn-danger !py-0.5 !px-2 !text-[11px]"
                                          disabled={busy}
                                          onClick={() => revokeOne(a, sess.family_id, sess.device_name || sess.family_id)}
                                        >
                                          <XCircle className="w-3 h-3" />
                                          {zh ? "撤销" : "Revoke"}
                                        </button>
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
              <div className="flex items-center justify-between gap-3 px-4 py-2.5 border-t border-[var(--border-color)] bg-[var(--bg-subtle)] text-[11.5px] text-[var(--text-muted)]">
                <span className="tnum">
                  {zh
                    ? `共 ${total.toLocaleString()} 位用户 · 第 ${page} / ${pageCount} 页`
                    : `${total.toLocaleString()} users · page ${page} of ${pageCount}`}
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    className="btn !py-1 !px-2"
                    disabled={offset === 0 || usersLoading}
                    onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                    {zh ? "上一页" : "Prev"}
                  </button>
                  <button
                    type="button"
                    className="btn !py-1 !px-2"
                    disabled={page >= pageCount || usersLoading}
                    onClick={() => setOffset((o) => o + PAGE_SIZE)}
                  >
                    {zh ? "下一页" : "Next"}
                    <ChevronRight className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>
          </div>
        )}

        {/* ---------------- Invite Codes ---------------- */}
        {sub === "invites" && (
          <div className="space-y-3" role="tabpanel" id="admin-panel-invites" aria-labelledby="admin-tab-invites">
            <form
              className="card p-4 flex flex-wrap items-end gap-4"
              onSubmit={(e) => {
                e.preventDefault();
                void createInvite();
              }}
            >
              <label className="space-y-1">
                <span className="block section-label">{zh ? "可用次数" : "Max uses"}</span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  step={1}
                  value={maxUsesInput}
                  onChange={(e) => setMaxUsesInput(e.target.value)}
                  className="field w-24 text-center tnum"
                  aria-invalid={!maxUsesValid}
                  style={maxUsesValid ? undefined : { borderColor: "var(--danger)" }}
                />
              </label>
              <div className="space-y-1">
                <span className="block section-label">{zh ? "有效期" : "Expires after"}</span>
                <div className="segmented" role="group">
                  {(
                    [
                      ["24", "24h"],
                      ["168", zh ? "7 天" : "7d"],
                      ["720", zh ? "30 天" : "30d"],
                      ["never", zh ? "永不过期" : "Never"],
                    ] as Array<[TtlPreset, string]>
                  ).map(([id, label]) => (
                    <button key={id} type="button" aria-pressed={ttlPreset === id} onClick={() => setTtlPreset(id)}>
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              <button type="submit" className="btn btn-primary" disabled={!maxUsesValid || creatingInvite}>
                {creatingInvite ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
                {zh ? "生成邀请码" : "Create Invite"}
              </button>
              {!maxUsesValid && (
                <span className="text-[11.5px] text-[var(--danger)]">{zh ? "次数需为 1–100 的整数" : "Use a whole number from 1 to 100"}</span>
              )}
            </form>

            <div className="card overflow-hidden">
              {invitesLoading && invites.length === 0 ? (
                <div className="divide-y divide-[var(--border-color)]">
                  {[0, 1, 2].map((i) => (
                    <div key={i} className="h-12 animate-pulse bg-[var(--bg-subtle)]/50" />
                  ))}
                </div>
              ) : invites.length === 0 ? (
                <div className="empty-state py-12">
                  <div className="empty-state-icon">
                    <Ticket className="w-5 h-5" />
                  </div>
                  <div className="font-semibold text-[var(--text-secondary)]">{zh ? "还没有邀请码" : "No invite codes yet"}</div>
                </div>
              ) : (
                <table className="w-full text-xs">
                  <thead className="text-[10.5px] text-[var(--text-muted)] bg-[var(--bg-subtle)] border-b border-[var(--border-color)]">
                    <tr>
                      <th className="text-left font-semibold px-4 py-2">{zh ? "邀请码" : "Code"}</th>
                      <th className="text-left font-semibold px-3 py-2">{zh ? "状态" : "Status"}</th>
                      <th className="text-left font-semibold px-3 py-2">{zh ? "使用" : "Usage"}</th>
                      <th className="text-left font-semibold px-3 py-2">{zh ? "过期时间" : "Expires"}</th>
                      <th className="text-left font-semibold px-3 py-2">{zh ? "创建" : "Created"}</th>
                      <th className="px-4 py-2" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-color)]">
                    {invites.map((inv) => {
                      const st = resolveInviteStatus(inv);
                      const stMeta =
                        st === "active"
                          ? { tone: "success" as const, label: zh ? "有效" : "Active" }
                          : st === "revoked"
                            ? { tone: "danger" as const, label: zh ? "已作废" : "Revoked" }
                            : st === "expired"
                              ? { tone: "muted" as const, label: zh ? "已过期" : "Expired" }
                              : { tone: "warning" as const, label: zh ? "已用完" : "Used Up" };
                      const usagePct = inv.max_uses > 0 ? Math.min(100, (inv.uses_count / inv.max_uses) * 100) : 0;
                      return (
                        <tr key={inv.code} className={`row-hover ${newestCode === inv.code ? "bg-[var(--accent-soft)]" : ""}`}>
                          <td className="px-4 py-2">
                            <div className="flex items-center gap-1.5">
                              <code className="font-mono text-[12.5px] font-semibold tracking-wider select-all">{inv.code}</code>
                              <button
                                type="button"
                                onClick={() => void copyCode(inv.code)}
                                className="p-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
                                title={zh ? "复制" : "Copy"}
                                aria-label={zh ? `复制 ${inv.code}` : `Copy ${inv.code}`}
                              >
                                {copiedCode === inv.code ? (
                                  <Check className="w-3.5 h-3.5 text-[var(--success)]" />
                                ) : (
                                  <Copy className="w-3.5 h-3.5" />
                                )}
                              </button>
                            </div>
                          </td>
                          <td className="px-3 py-2">
                            <Chip tone={stMeta.tone}>{stMeta.label}</Chip>
                          </td>
                          <td className="px-3 py-2">
                            <div className="flex items-center gap-2">
                              <span className="tnum font-semibold">
                                {inv.uses_count}/{inv.max_uses}
                              </span>
                              <span className="w-16 h-1.5 rounded-full bg-[var(--bg-subtle)] border border-[var(--border-color)] overflow-hidden">
                                <span className="block h-full rounded-full bg-[var(--accent)]" style={{ width: `${usagePct}%` }} />
                              </span>
                            </div>
                          </td>
                          <td className="px-3 py-2 tnum text-[var(--text-secondary)]" title={fmtDateTime(inv.expires_at)}>
                            {inv.expires_at ? fmtDateTime(inv.expires_at) : zh ? "永不过期" : "Never"}
                          </td>
                          <td className="px-3 py-2 tnum text-[var(--text-secondary)]">
                            {fmtRelative(inv.created_at, zh)}
                            {inv.created_by_name && <span className="text-[var(--text-muted)]"> · {inv.created_by_name}</span>}
                          </td>
                          <td className="px-4 py-2">
                            <div className="flex items-center justify-end gap-1.5">
                              {st === "active" && (
                                <button type="button" className="btn !py-0.5 !px-2 !text-[11px]" onClick={() => void inviteAction(inv.code, "revoke")}>
                                  <XCircle className="w-3 h-3" />
                                  {zh ? "作废" : "Revoke"}
                                </button>
                              )}
                              <button
                                type="button"
                                className="btn btn-danger !py-0.5 !px-2 !text-[11px]"
                                onClick={() =>
                                  setConfirm({
                                    title: zh ? `删除邀请码 ${inv.code}？` : `Delete invite ${inv.code}?`,
                                    body: zh
                                      ? "该邀请码会被永久移除，已经通过它注册的账号不受影响。"
                                      : "The code is removed permanently. Accounts that already used it are unaffected.",
                                    confirmLabel: zh ? "删除" : "Delete",
                                    danger: true,
                                    onConfirm: () => inviteAction(inv.code, "delete"),
                                  })
                                }
                              >
                                <Trash2 className="w-3 h-3" />
                                {zh ? "删除" : "Delete"}
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}

        {/* ---------------- Audit Log ---------------- */}
        {sub === "audit" && (
          <div className="card overflow-hidden" role="tabpanel" id="admin-panel-audit" aria-labelledby="admin-tab-audit">
            <div className="card-header !px-4">
              <span className="text-xs font-bold">{playerFilter
                  ? zh
                    ? `与 ${playerFilter.label} 相关的最近 100 条记录`
                    : `Latest 100 events for ${playerFilter.label}`
                  : zh
                    ? "最近 100 条记录"
                    : "Latest 100 events"}</span>
              <button type="button" className="btn !py-0.5 !px-2 !text-[11px]" onClick={() => void loadAudit()} disabled={auditLoading}>
                <RefreshCw className={`w-3 h-3 ${auditLoading ? "animate-spin" : ""}`} />
                {zh ? "刷新" : "Refresh"}
              </button>
            </div>
            {auditLoading && audit.length === 0 ? (
              <div className="divide-y divide-[var(--border-color)]">
                {[0, 1, 2, 3].map((i) => (
                  <div key={i} className="h-12 animate-pulse bg-[var(--bg-subtle)]/50" />
                ))}
              </div>
            ) : audit.length === 0 ? (
              <div className="empty-state py-12">
                <div className="empty-state-icon">
                  <ClipboardList className="w-5 h-5" />
                </div>
                <div className="font-semibold text-[var(--text-secondary)]">{zh ? "暂无审计记录" : "No audit events"}</div>
              </div>
            ) : (
              <ol className="divide-y divide-[var(--border-color)]">
                {audit.map((log) => (
                  <li key={log.id} className="px-4 py-2.5 flex items-start gap-3 row-hover">
                    <span className="mt-0.5 shrink-0">
                      <Chip tone={auditTone(log.action)}>{log.action}</Chip>
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="text-[12.5px]">
                        <span className="font-semibold">{log.account_display_name || log.account_id}</span>
                        <span className="ml-1.5 text-[var(--text-muted)]">
                          {log.account_email || (log.account_discord_username ? `@${log.account_discord_username}` : "")}
                        </span>
                      </div>
                      {summarizeDetail(log.detail) && (
                        <div className="mt-0.5 font-mono text-[11px] text-[var(--text-secondary)] break-all">
                          {summarizeDetail(log.detail)}
                        </div>
                      )}
                    </div>
                    <time className="shrink-0 text-[11px] text-[var(--text-muted)] text-right" title={fmtDateTime(log.created_at)}>
                      <div>{fmtRelative(log.created_at, zh)}</div>
                      <div className="text-[10.5px] opacity-80">{fmtDateTime(log.created_at)}</div>
                    </time>
                  </li>
                ))}
              </ol>
            )}
          </div>
        )}
      </div>

      {confirm && (
        <ConfirmModal
          lang={lang}
          state={confirm}
          busy={confirmBusy}
          onCancel={() => !confirmBusy && setConfirm(null)}
          onRun={async (fn) => {
            setConfirmBusy(true);
            try {
              await fn();
            } finally {
              if (mountedRef.current) {
                setConfirmBusy(false);
                setConfirm(null);
              }
            }
          }}
        />
      )}
    </div>
  );
};

function auditTone(action: string): Parameters<typeof toneStyle>[0] {
  const a = action.toLowerCase();
  if (a.includes("delete") || a.includes("ban") || a.includes("revoke") || a.includes("reuse")) return "danger";
  if (a.includes("unapprove") || a.includes("deactivat") || a.includes("reset")) return "warning";
  if (a.includes("approve") || a.includes("register") || a.includes("verified") || a.includes("activ")) return "success";
  if (a.includes("invite") || a.includes("link") || a.includes("email")) return "accent";
  return "muted";
}

function summarizeDetail(detail: Record<string, unknown> | null | undefined): string {
  if (!detail || typeof detail !== "object") return "";
  const parts: string[] = [];
  for (const [k, v] of Object.entries(detail)) {
    if (v === null || v === undefined || v === "") continue;
    let val: string;
    if (typeof v === "object") {
      try {
        val = JSON.stringify(v);
      } catch {
        val = String(v);
      }
    } else {
      val = String(v);
    }
    if (val.length > 64) val = `${val.slice(0, 61)}…`;
    parts.push(`${k}=${val}`);
    if (parts.length >= 6) break;
  }
  return parts.join("  ·  ");
}

const ConfirmModal: React.FC<{
  lang: Lang;
  state: ConfirmState;
  busy: boolean;
  onCancel: () => void;
  onRun: (fn: () => Promise<void>) => Promise<void>;
}> = ({ lang, state, busy, onCancel, onRun }) => {
  const zh = lang === "zh";
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px] flex items-center justify-center p-6" onClick={onCancel}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={state.title}
        className="card w-full max-w-md overflow-hidden animate-in shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {state.danger && <div className="h-1" style={{ background: "var(--danger)" }} />}
        <div className="p-5 space-y-3">
          <div className="flex items-start gap-3">
            {state.danger && (
              <div
                className="w-9 h-9 rounded-xl flex items-center justify-center shrink-0"
                style={{ background: "color-mix(in srgb, var(--danger) 12%, transparent)", color: "var(--danger)" }}
              >
                <AlertTriangle className="w-4.5 h-4.5" />
              </div>
            )}
            <div className="min-w-0 flex-1">
              <h2 className="text-[15px] font-bold">{state.title}</h2>
              <div className="mt-1.5 text-[12.5px] leading-relaxed text-[var(--text-secondary)]">{state.body}</div>
            </div>
          </div>
          <div className="flex items-center justify-end gap-2 pt-1">
            <button type="button" className="btn" onClick={onCancel} disabled={busy}>
              {zh ? "取消" : "Cancel"}
            </button>
            {state.secondary && (
              <button type="button" className="btn" disabled={busy} onClick={() => void onRun(state.secondary!.onClick)}>
                <Ban className="w-3.5 h-3.5" />
                {state.secondary.label}
              </button>
            )}
            <button
              type="button"
              className="btn"
              style={state.danger ? { background: "var(--danger)", color: "#fff", borderColor: "transparent" } : undefined}
              disabled={busy}
              autoFocus
              onClick={() => void onRun(state.onConfirm)}
            >
              {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              {state.confirmLabel}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
