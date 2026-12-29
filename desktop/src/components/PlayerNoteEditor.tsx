import React, { useState } from "react";
import { Plus, Trash2, X } from "lucide-react";
import {
  MAX_TAGS, MAX_TAG_LENGTH, QUICK_TAGS, usePlayerNotes, type EntryDraft, type NoteTarget,
} from "../lib/playerNotes";
import type { Lang } from "../types";

interface Props {
  target: NoteTarget;
  lang: Lang;
  /** Saved with a new remark, so it is clear later which battle it was about. */
  battle?: Omit<EntryDraft, "text">;
}

/** Tags and dated remarks about one player. Private to the signed-in account. */
export function PlayerNoteEditor({ target, lang, battle }: Props) {
  const zh = lang === "zh";
  const api = usePlayerNotes();
  const [text, setText] = useState("");
  const [customTag, setCustomTag] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!api) return null;

  const note = api.find(target.realm, target.account_id);
  const tags = note?.tags ?? [];
  const suggestions = QUICK_TAGS.map((t) => (zh ? t.zh : t.en)).filter((t) => !tags.includes(t));

  const run = async (action: () => Promise<boolean>, done?: () => void) => {
    if (busy) return;
    setBusy(true);
    const ok = await action();
    setBusy(false);
    setFailed(!ok);
    if (ok) done?.();
  };
  const addTag = (tag: string, done?: () => void) => {
    const clean = tag.trim().slice(0, MAX_TAG_LENGTH);
    if (!clean || tags.includes(clean) || tags.length >= MAX_TAGS) return;
    void run(() => api.addTag(target, clean), done);
  };

  if (api.status !== "ready") {
    return (
      <section className="card p-3 flex items-center gap-2 text-[12px]" data-testid="player-note-editor">
        <h3 className="text-[13px] font-semibold flex-1">{zh ? "小本本" : "Notebook"}</h3>
        {api.status === "loading" ? (
          <span role="status" className="text-[var(--text-secondary)]">{zh ? "加载中…" : "Loading…"}</span>
        ) : (
          <>
            <span role="alert">{zh ? "加载失败。" : "Couldn't load."}</span>
            <button type="button" className="btn !px-2 !py-1" onClick={() => void api.reload()}>{zh ? "重试" : "Try again"}</button>
          </>
        )}
      </section>
    );
  }

  return (
    <section className="card p-3 space-y-2" data-testid="player-note-editor">
      <h3 className="text-[13px] font-semibold">{zh ? "小本本" : "Notebook"}</h3>
      <div className="flex flex-wrap gap-1.5">
        {tags.map((t) => (
          <button key={t} type="button" disabled={busy} className="chip chip-good cursor-pointer"
            aria-label={zh ? `取下标签 ${t}` : `Remove tag ${t}`}
            onClick={() => void run(() => api.removeTag(target, t))}>
            {t}<X className="w-3 h-3" />
          </button>
        ))}
        {tags.length < MAX_TAGS && suggestions.map((t) => (
          <button key={t} type="button" disabled={busy} className="chip chip-neutral cursor-pointer"
            aria-label={zh ? `贴上标签 ${t}` : `Add tag ${t}`} onClick={() => addTag(t)}>
            <Plus className="w-3 h-3" />{t}
          </button>
        ))}
      </div>
      {tags.length < MAX_TAGS && (
        <form className="flex gap-1.5" onSubmit={(e) => { e.preventDefault(); addTag(customTag, () => setCustomTag("")); }}>
          <input className="field flex-1 !py-1 !px-2 text-[12px]" value={customTag} maxLength={MAX_TAG_LENGTH}
            onChange={(e) => setCustomTag(e.target.value)} placeholder={zh ? "自定义标签" : "Custom tag"}
            aria-label={zh ? "自定义标签" : "Custom tag"} />
          <button type="submit" className="btn !px-2 !py-1" disabled={busy || !customTag.trim()}>{zh ? "贴上" : "Add"}</button>
        </form>
      )}
      <form className="flex gap-1.5" onSubmit={(e) => {
        e.preventDefault();
        const clean = text.trim();
        if (!clean) return;
        void run(
          () => api.addEntry(target, { text: clean, map_name: "", ship_name_zh: "", ship_name_en: "", ...battle }),
          () => setText("")
        );
      }}>
        <input className="field flex-1 !py-1 !px-2 text-[12px]" value={text} maxLength={500}
          onChange={(e) => setText(e.target.value)} placeholder={zh ? "记一笔…" : "Write a remark…"}
          aria-label={zh ? "记一笔" : "Remark"} />
        <button type="submit" className="btn !px-2 !py-1" disabled={busy || !text.trim()}>{zh ? "记下" : "Save"}</button>
      </form>
      {failed && <div role="alert" className="text-[12px] text-[var(--danger)]">{zh ? "没有保存成功，请重试。" : "Couldn't save. Try again."}</div>}
      {note && note.entries.length > 0 && (
        <ul className="space-y-1.5">
          {note.entries.map((e) => (
            <li key={e.id} className="flex items-start gap-2 text-[12px]">
              <div className="min-w-0 flex-1">
                <div className="break-words [overflow-wrap:anywhere] text-[var(--text-primary)]">{e.text}</div>
                <div className="meta !text-[var(--text-secondary)]">
                  {[new Date(e.at * 1000).toLocaleDateString("en-CA"), e.map_name, zh ? e.ship_name_zh : e.ship_name_en]
                    .filter(Boolean).join(" · ")}
                </div>
              </div>
              <button type="button" disabled={busy} className="p-1 cursor-pointer text-[var(--text-muted)] hover:text-[var(--danger)]"
                aria-label={zh ? "删除这条" : "Delete remark"} onClick={() => void run(() => api.removeEntry(target, e.id))}>
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
