import type { AdminWindow } from "../../types";
import React from "react";
import { AlertCircle, RefreshCw } from "lucide-react";
import type { ApiEnvelope } from "../../lib/bridge";

/** AdminView's API helper: returns null after it has already handled a 403 or network error. */
export type AdminCall = <T>(
  method: "GET" | "POST" | "PUT" | "DELETE",
  path: string,
  body?: unknown
) => Promise<ApiEnvelope<T> | null>;

export function errorText(res: ApiEnvelope<unknown> | null, zh: boolean): string {
  if (!res) return zh ? "请求失败（网络或权限问题）。" : "Request failed (network or permission).";
  const detail = (res.body as { detail?: unknown } | null)?.detail;
  if (res.status === 404) return zh ? "服务器暂不支持此功能，或对象不存在。" : "Not available on this server, or not found.";
  if (res.status === 429) return zh ? "请求过于频繁，请稍后再试。" : "Too many requests — try again later.";
  return typeof detail === "string" ? detail : zh ? `请求失败（${res.status}）` : `Request failed (${res.status})`;
}

export function PanelState({
  loading,
  error,
  empty,
  zh,
  onRetry,
  height = 160,
  emptyText,
}: {
  loading: boolean;
  error: string | null;
  empty: boolean;
  zh: boolean;
  onRetry: () => void;
  height?: number;
  emptyText?: string;
}) {
  if (error) {
    return (
      <div className="flex flex-col items-center justify-center gap-2 text-[12px] text-[var(--danger)]" style={{ minHeight: height }} role="alert">
        <span className="inline-flex items-center gap-1.5">
          <AlertCircle className="w-3.5 h-3.5" /> {error}
        </span>
        <button type="button" className="btn" onClick={onRetry}>
          <RefreshCw className="w-3.5 h-3.5" /> {zh ? "重试" : "Retry"}
        </button>
      </div>
    );
  }
  if (loading) {
    return <div className="rounded-[6px] bg-[var(--bg-subtle)] animate-pulse" style={{ height }} aria-busy="true" />;
  }
  if (empty) {
    return (
      <div className="flex items-center justify-center text-[12px] text-[var(--text-muted)]" style={{ minHeight: height }}>
        {emptyText ?? (zh ? "此时间段内没有数据" : "No data in this window")}
      </div>
    );
  }
  return null;
}

export function fmtPct(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)}%`;
}

export function fmtBytes(n: number): string {
  if (n >= 1 << 30) return `${(n / (1 << 30)).toFixed(2)} GB`;
  if (n >= 1 << 20) return `${(n / (1 << 20)).toFixed(1)} MB`;
  return `${Math.round(n / 1024)} KB`;
}

export function utcDayLabel(day: number, withYear = false): string {
  const d = new Date(day * 1000);
  const md = `${d.getUTCMonth() + 1}/${d.getUTCDate()}`;
  return withYear ? `${String(d.getUTCFullYear()).slice(2)}/${md}` : md;
}

/** Shared window switcher options for the admin overview / player pages. */
export function adminWindowOptions(zh: boolean): Array<[AdminWindow, string]> {
  return [
    ["24h", "24h"],
    ["7d", zh ? "7 天" : "7d"],
    ["30d", zh ? "30 天" : "30d"],
    ["90d", zh ? "90 天" : "90d"],
    ["365d", zh ? "1 年" : "1y"],
    ["all", zh ? "总计" : "All"],
  ];
}

/** "per day" / "per week" wording for a series bucket width. */
export function bucketWord(bucketSec: number | undefined, zh: boolean): { adj: string; per: string } {
  const weeks = Math.round((bucketSec ?? 86400) / (7 * 86400));
  if (!bucketSec || bucketSec < 7 * 86400) return { adj: zh ? "每日" : "per day", per: zh ? "UTC 日期" : "UTC days" };
  if (weeks === 1) return { adj: zh ? "每周" : "per week", per: zh ? "按周汇总" : "weekly buckets" };
  return { adj: zh ? `每 ${weeks} 周` : `per ${weeks} weeks`, per: zh ? `按 ${weeks} 周汇总` : `${weeks}-week buckets` };
}
