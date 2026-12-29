import React, { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { noteKey, usePlayerNotes } from "../lib/playerNotes";
import type { Lang } from "../types";
import { PlayerNoteEditor } from "./PlayerNoteEditor";

/** Everyone the user has tagged or written about. */
export function NotebookView({ lang }: { lang: Lang }) {
  const zh = lang === "zh";
  const api = usePlayerNotes();
  const [query, setQuery] = useState("");
  const [openKey, setOpenKey] = useState<string | null>(null);
  const [confirmKey, setConfirmKey] = useState<string | null>(null);
  if (!api) return null;

  const needle = query.trim().toLowerCase();
  const shown = api.notes.filter((n) =>
    !needle || [n.nickname, ...n.tags, ...n.entries.map((e) => e.text)].some((s) => s.toLowerCase().includes(needle))
  );

  return (
    <div className="chrome-safe-t h-full overflow-y-auto p-5 space-y-3">
      <div className="flex items-center gap-2">
        <h2 className="text-[16px] font-semibold flex-1">{zh ? "小本本" : "Notebook"}</h2>
        <input className="field !py-1 !px-2 text-[12px] w-56" value={query} onChange={(e) => setQuery(e.target.value)}
          placeholder={zh ? "搜名字、标签、记录" : "Search names, tags, remarks"} aria-label={zh ? "搜索" : "Search"} />
      </div>
      {api.status === "loading" && <div className="empty-state py-16"><Loader2 className="w-4 h-4 animate-spin" /></div>}
      {api.status === "error" && (
        <div className="alert" role="alert">
          <span className="flex-1">{zh ? "加载失败。" : "Couldn't load the notebook."}</span>
          <button type="button" className="btn !px-2 !py-1" onClick={() => void api.reload()}>{zh ? "重试" : "Try again"}</button>
        </div>
      )}
      {api.status === "ready" && shown.length === 0 && (
        <div className="empty-state py-16">
          {needle
            ? zh ? "没有匹配的玩家。" : "No matching players."
            : zh ? "还没有记过人。在雷达或战后点开一名玩家即可贴标签、记一笔。" : "Nobody here yet. Open a player in the radar or post-game view to tag them."}
        </div>
      )}
      <ul className="space-y-2">
        {shown.map((n) => {
          const key = noteKey(n.realm, n.account_id);
          const target = { realm: n.realm, account_id: n.account_id, nickname: n.nickname };
          return (
            <li key={key} className="card overflow-hidden">
              <div className="flex items-center gap-2 px-3 py-2">
                <button type="button" className="flex-1 min-w-0 flex items-center gap-2 text-left cursor-pointer"
                  aria-expanded={openKey === key} onClick={() => setOpenKey(openKey === key ? null : key)}>
                  <span className="text-[11px] num text-[var(--text-secondary)] uppercase">{n.realm}</span>
                  <span className="font-semibold text-[13px] truncate">{n.nickname || `#${n.account_id}`}</span>
                  {n.tags.map((t) => <span key={t} className="chip chip-neutral">{t}</span>)}
                  <span className="ml-auto text-[12px] text-[var(--text-secondary)] truncate max-w-[45%]">{n.entries[0]?.text}</span>
                </button>
                {confirmKey === key ? (
                  <button type="button" className="btn !px-2 !py-1 text-[var(--danger)]" onBlur={() => setConfirmKey(null)}
                    onClick={() => { setConfirmKey(null); void api.removeNote(target); }} autoFocus>
                    {zh ? "确认删除" : "Delete all"}
                  </button>
                ) : (
                  <button type="button" className="p-1 cursor-pointer text-[var(--text-muted)] hover:text-[var(--danger)]"
                    aria-label={zh ? `删除 ${n.nickname}` : `Delete ${n.nickname}`} onClick={() => setConfirmKey(key)}>
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              {openKey === key && <div className="px-3 pb-3"><PlayerNoteEditor target={target} lang={lang} /></div>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
