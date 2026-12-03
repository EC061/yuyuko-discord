import React from "react";
import { AlertTriangle, CornerLeftUp, FolderOpen, FolderSearch, X } from "lucide-react";
import type { Lang, WowsPathStatus } from "../types";

const ERROR_TEXT: Record<string, { zh: string; en: string }> = {
  missing_wows_structure: {
    zh: "该文件夹不是有效的《战舰世界》安装目录。",
    en: "This folder isn't a valid World of Warships install.",
  },
  selected_subfolder: {
    zh: "所选为子文件夹，请选择游戏根目录。",
    en: "You picked a subfolder; select the game root folder.",
  },
  not_a_directory: { zh: "所选路径不是文件夹或无法访问。", en: "Path isn't a folder or can't be accessed." },
  unc_not_allowed: {
    zh: "不支持网络共享 (UNC) 路径，请选择本地目录。",
    en: "Network (UNC) paths aren't supported; pick a local folder.",
  },
  replays_path_is_file: {
    zh: "游戏目录中的 replays 是文件而非文件夹。",
    en: "`replays` entry is a file, not a folder.",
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
  keptPath?: string | null;
  onUseSuggested: (path: string) => void;
  onPickAgain: () => void;
  onDismiss: () => void;
  compact?: boolean;
}

/** Dismissible alert for a rejected WoWS folder pick. */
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
      <div className="min-w-0 flex-1 space-y-1">
        <div className="font-semibold text-[var(--text-primary)]">{describePathError(notice.error, zh)}</div>
        <div className="font-mono text-[11px] break-all text-[var(--text-secondary)]">{notice.path || "—"}</div>
        {missing.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--text-secondary)]">
            <span>{zh ? "缺少：" : "Missing:"}</span>
            {missing.map((m) => (
              <code key={m} className="chip chip-neutral font-mono">
                {m}
              </code>
            ))}
          </div>
        )}
        {keptPath && (
          <div className="meta">
            {zh ? "保留原目录：" : "Kept: "}
            <span className="font-mono">{keptPath}</span>
          </div>
        )}
        <div className="flex flex-wrap gap-1.5 pt-0.5">
          {notice.suggested_path && (
            <button type="button" className="btn btn-primary !py-1" onClick={() => onUseSuggested(notice.suggested_path!)}>
              <CornerLeftUp className="w-3.5 h-3.5" />
              {zh ? "使用上级目录" : "Use Parent"}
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
        className="p-1 -m-1 rounded-md text-[var(--text-muted)] hover:text-[var(--text-primary)] hover:bg-[var(--bg-subtle)] cursor-pointer"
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
      <div className="min-w-0 flex-1 text-[12px] text-[var(--text-primary)]">
        {zh ? "尚未设置游戏目录，请选择包含 WorldOfWarships.exe 的根目录。" : "WoWS folder not set — select the root containing WorldOfWarships.exe."}
      </div>
      <button type="button" className="btn btn-primary shrink-0 !py-1" onClick={onPick} disabled={busy}>
        <FolderOpen className="w-3.5 h-3.5" />
        {zh ? "选择目录" : "Select Folder"}
      </button>
    </div>
  );
};
