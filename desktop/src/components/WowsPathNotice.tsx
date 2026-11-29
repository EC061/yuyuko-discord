import React from "react";
import { AlertTriangle, CornerLeftUp, FolderOpen, FolderSearch, X } from "lucide-react";
import type { Lang, WowsPathStatus } from "../types";

const ERROR_TEXT: Record<string, { zh: string; en: string }> = {
  missing_wows_structure: {
    zh: "该文件夹不是有效的《战舰世界》安装目录。",
    en: "This folder isn't a valid World of Warships install.",
  },
  selected_subfolder: {
    zh: "你选择的是游戏目录中的子文件夹，而不是游戏根目录。",
    en: "You picked a subfolder inside the game directory instead of its root.",
  },
  not_a_directory: { zh: "所选路径不是文件夹或无法访问。", en: "The selected path isn't a folder or can't be accessed." },
  unc_not_allowed: {
    zh: "不支持网络共享 (UNC) 路径，请选择本地磁盘上的游戏目录。",
    en: "Network (UNC) paths aren't supported; pick the game folder on a local drive.",
  },
  replays_path_is_file: {
    zh: "游戏目录中的 replays 是一个文件而不是文件夹。",
    en: "The game's `replays` entry is a file, not a folder.",
  },
  not_found: { zh: "未找到游戏安装目录。", en: "Game install not found." },
};

export function describePathError(code: string | null | undefined, zh: boolean): string {
  const t = code ? ERROR_TEXT[code] : undefined;
  if (t) return zh ? t.zh : t.en;
  return zh ? `目录校验失败${code ? `（${code}）` : ""}。` : `Folder validation failed${code ? ` (${code})` : ""}.`;
}

interface NoticeProps {
  lang: Lang;
  notice: WowsPathStatus;
  /** Whether a previously working folder is still active (so we can reassure the user). */
  keptPath?: string | null;
  onUseSuggested: (path: string) => void;
  onPickAgain: () => void;
  onDismiss: () => void;
  compact?: boolean;
}

/** Dismissible danger banner for a rejected WoWS folder pick. */
export const WowsPathNotice: React.FC<NoticeProps> = ({
  lang,
  notice,
  keptPath,
  onUseSuggested,
  onPickAgain,
  onDismiss,
  compact,
}) => {
  const zh = lang === "zh";
  const missing = notice.missing_items || [];
  return (
    <div className={`alert alert-danger animate-in ${compact ? "!py-2" : ""}`} role="alert">
      <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="font-semibold text-[var(--text-primary)]">
          {zh ? "无法使用所选的游戏目录" : "Can't use the selected game folder"}
        </div>
        <div className="font-mono text-[11px] break-all text-[var(--text-secondary)]">{notice.path || "—"}</div>
        <div className="text-[var(--text-secondary)]">{describePathError(notice.error, zh)}</div>
        {missing.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-[var(--text-secondary)]">
            <span>{zh ? "缺少：" : "Missing:"}</span>
            {missing.map((m) => (
              <code
                key={m}
                className="px-1.5 py-px rounded-md text-[11px] border"
                style={{
                  color: "var(--danger)",
                  borderColor: "color-mix(in srgb, var(--danger) 30%, transparent)",
                  background: "color-mix(in srgb, var(--danger) 7%, transparent)",
                }}
              >
                {m}
              </code>
            ))}
          </div>
        )}
        {keptPath && (
          <div className="text-[11px] text-[var(--text-muted)]">
            {zh ? "仍在使用之前的有效目录：" : "Still using your previous valid folder: "}
            <span className="font-mono">{keptPath}</span>
          </div>
        )}
        <div className="flex flex-wrap gap-1.5 pt-0.5">
          {notice.suggested_path && (
            <button type="button" className="btn btn-primary !py-1" onClick={() => onUseSuggested(notice.suggested_path!)}>
              <CornerLeftUp className="w-3.5 h-3.5" />
              {zh ? "使用上级目录" : "Use Parent Folder"}
              <span className="font-mono font-normal opacity-85 max-w-[260px] truncate">{notice.suggested_path}</span>
            </button>
          )}
          <button type="button" className="btn !py-1" onClick={onPickAgain}>
            <FolderOpen className="w-3.5 h-3.5" />
            {zh ? "重新选择" : "Choose Again"}
          </button>
        </div>
      </div>
      <button
        type="button"
        onClick={onDismiss}
        className="p-1 -m-1 rounded-md opacity-70 hover:opacity-100 hover:bg-[color-mix(in_srgb,var(--danger)_12%,transparent)] cursor-pointer"
        aria-label={zh ? "关闭提示" : "Dismiss"}
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
};

/** Proactive prompt shown when no valid game folder is configured. */
export const WowsSetupPrompt: React.FC<{ lang: Lang; onPick: () => void; busy?: boolean }> = ({ lang, onPick, busy }) => {
  const zh = lang === "zh";
  return (
    <div className="alert alert-warning animate-in items-center" role="status">
      <FolderSearch className="w-4 h-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <span className="font-semibold text-[var(--text-primary)]">
          {zh ? "尚未设置《战舰世界》游戏目录" : "World of Warships folder not set"}
        </span>
        <span className="ml-2 text-[var(--text-secondary)]">
          {zh
            ? "选择游戏根目录（包含 WorldOfWarships.exe）以启用实时雷达自动监听。"
            : "Pick the game root (with WorldOfWarships.exe) to enable automatic Live Radar."}
        </span>
      </div>
      <button type="button" className="btn btn-primary shrink-0 !py-1" onClick={onPick} disabled={busy}>
        <FolderOpen className="w-3.5 h-3.5" />
        {zh ? "选择游戏目录" : "Select WoWS Folder"}
      </button>
    </div>
  );
};
