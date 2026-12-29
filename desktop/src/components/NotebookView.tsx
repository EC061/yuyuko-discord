import React, { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { noteKey, tagLabel, usePlayerNotes, type PlayerNote } from "../lib/playerNotes";
import type { Lang } from "../types";
import { PlayerNoteEditor } from "./PlayerNoteEditor";

/** Everyone the user has tagged or written about. */
export function NotebookView({ lang }: { lang: Lang }) {
  const zh = lang === "zh";
  const api = usePlayerNotes();
  const [query, setQuery] = useState("");
  /** Kept as opened, so the row stays when its last tag is removed while it is being edited. */
  const [opened, setOpened] = useState<PlayerNote | null>(null);
  const [order, setOrder] = useState<ReadonlyMap<string, number>>(() => new Map());
  const [confirmKey, setConfirmKey] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  if (!api) return null;

  const needle = query.trim().toLowerCase();
  const keyOf = (n: PlayerNote) => noteKey(n.realm, n.account_id);
  const openKey = opened && keyOf(opened);
  const matches = (n: PlayerNote) =>
    !needle ||
    [n.nickname, ...n.tags, ...n.tags.map((t) => tagLabel(t, "en")), ...n.entries.map((e) => e.text)].some((s) =>
      s.toLowerCase().includes(needle)
    );
  const shown = api.notes.filter((n) => matches(n) || keyOf(n) === openKey);
  if (opened && !api.notes.some((n) => keyOf(n) === openKey)) shown.push({ ...opened, tags: [], entries: [] });
  // Every edit makes a note the newest. Hold the order while a row is open, so it does not move away.
  if (opened) shown.sort((a, b) => (order.get(keyOf(a)) ?? -1) - (order.get(keyOf(b)) ?? -1));

  const removeNote = async (n: PlayerNote) => {
    setConfirmKey(null);
    const ok = await api.removeNote(n);
    setFailed(!ok);
    if (ok) setOpened((o) => (o && keyOf(o) === keyOf(n) ? null : o));
  };

  return (
    <div className="chrome-safe-t h-full overflow-y-auto p-5 space-y-3">
      <div className="flex items-center gap-2">
        <h2 className="text-[16px] font-semibold flex-1">{zh ? "小本本" : "Notebook"}</h2>
        <input className="field !py-1 !px-2 text-[12px] w-56" value={query} onChange={(e) => setQuery(e.target.value)}
          placeholder={zh ? "搜名字、标签、记录" : "Search names, tags, remarks"} aria-label={zh ? "搜索" : "Search"} />
      </div>
      {api.status === "loading" && (
        <div className="empty-state py-16" role="status" aria-label={zh ? "加载中" : "Loading"}>
          <Loader2 className="w-4 h-4 animate-spin" />
        </div>
      )}
      {failed && (
        <div className="alert alert-danger" role="alert">{zh ? "删除失败，请重试。" : "Couldn't delete the note. Try again."}</div>
      )}
      {api.status === "error" && (
        <div className="alert alert-danger" role="alert">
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
          const key = keyOf(n);
          const name = n.nickname || `#${n.account_id}`;
          const target = { realm: n.realm, account_id: n.account_id, nickname: n.nickname };
          return (
            <li key={key} className="card overflow-hidden">
              <div className="flex items-center gap-2 px-3 py-2">
                <button type="button" className="flex-1 min-w-0 flex flex-wrap items-center gap-x-2 gap-y-1 text-left cursor-pointer"
                  aria-expanded={openKey === key} onClick={() => {
                    setOrder(new Map(shown.map((s, i) => [keyOf(s), i])));
                    setOpened(openKey === key ? null : n);
                  }}>
                  <span className="text-[11px] num text-[var(--text-secondary)] uppercase">{n.realm}</span>
                  <span className="font-semibold text-[13px] truncate max-w-[16rem]">{name}</span>
                  {n.tags.map((t) => <span key={t} className="chip chip-neutral">{tagLabel(t, lang)}</span>)}
                  <span className="ml-auto text-[12px] text-[var(--text-secondary)] truncate max-w-[40%]">{n.entries[0]?.text}</span>
                </button>
                {confirmKey === key ? (
                  <button type="button" className="btn !px-2 !py-1 text-[var(--danger)]" onBlur={() => setConfirmKey(null)}
                    onKeyDown={(e) => { if (e.key === "Escape") setConfirmKey(null); }}
                    aria-label={zh ? `确认删除 ${name} 的全部记录` : `Delete everything about ${name}`}
                    onClick={() => void removeNote(n)} autoFocus>
                    {zh ? "确认删除" : "Confirm delete"}
                  </button>
                ) : (
                  <button type="button" className="p-1 cursor-pointer text-[var(--text-muted)] hover:text-[var(--danger)]"
                    aria-label={zh ? `删除 ${name}` : `Delete ${name}`} onClick={() => setConfirmKey(key)}>
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                )}
              </div>
              {openKey === key && <div className="px-3 pb-3"><PlayerNoteEditor target={target} lang={lang} heading={false} /></div>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
