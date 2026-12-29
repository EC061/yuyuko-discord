import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { Lang, Realm } from "../types";
import { apiRequest } from "./bridge";

export interface NoteEntry {
  id: string;
  at: number;
  text: string;
  map_name: string;
  ship_name_zh: string;
  ship_name_en: string;
}

export interface PlayerNote {
  realm: Realm;
  account_id: number;
  nickname: string;
  tags: string[];
  entries: NoteEntry[];
  created_at: number;
  updated_at: number;
}

export interface NoteTarget {
  realm: Realm;
  account_id: number;
  nickname: string;
}

export type EntryDraft = Pick<NoteEntry, "text" | "map_name" | "ship_name_zh" | "ship_name_en">;

/** Suggested tags. Notes store the Chinese text; `tagLabel` shows it in the current language. */
export const QUICK_TAGS: ReadonlyArray<{ zh: string; en: string }> = [
  { zh: "大佬", en: "Unicum" }, { zh: "好队友", en: "Good mate" }, { zh: "坑", en: "Liability" },
  { zh: "挂机", en: "AFK" }, { zh: "脏车", en: "Dirty div" }, { zh: "白字", en: "Toxic chat" },
];

/** Stored form of a typed tag: a preset written in either language is the same tag. */
export function canonicalTag(text: string): string {
  const clean = text.trim();
  const preset = QUICK_TAGS.find((t) => t.zh === clean || t.en.toLowerCase() === clean.toLowerCase());
  return preset ? preset.zh : clean;
}

export function tagLabel(tag: string, lang: Lang): string {
  return lang === "zh" ? tag : QUICK_TAGS.find((t) => t.zh === tag)?.en ?? tag;
}

export interface NoteDraft {
  text: string;
  tag: string;
}
const EMPTY_DRAFT: NoteDraft = { text: "", tag: "" };

export const MAX_TAGS = 8;
export const MAX_TAG_LENGTH = 16;

export const noteKey = (realm: string, accountId: number) => `${realm}:${accountId}`;

interface NotesApi {
  notes: PlayerNote[];
  status: "loading" | "ready" | "error";
  find: (realm: string, accountId: number | null | undefined) => PlayerNote | null;
  reload: () => Promise<void>;
  /** Each change resolves to false when the server refused or could not be reached. */
  addTag: (target: NoteTarget, tag: string) => Promise<boolean>;
  removeTag: (target: NoteTarget, tag: string) => Promise<boolean>;
  addEntry: (target: NoteTarget, draft: EntryDraft) => Promise<boolean>;
  removeEntry: (target: NoteTarget, entryId: string) => Promise<boolean>;
  removeNote: (target: NoteTarget) => Promise<boolean>;
  /** Unsaved text, shared by every editor of a player so closing a drawer never loses or repeats it. */
  draft: (target: NoteTarget) => NoteDraft;
  setDraft: (target: NoteTarget, change: Partial<NoteDraft>) => void;
  /** A change to this player is still being saved. */
  pending: (target: NoteTarget) => boolean;
}

const NotesContext = createContext<NotesApi | null>(null);

/** Null outside a provider (fixtures, tests): callers then hide notebook features. */
export const usePlayerNotes = () => useContext(NotesContext);

export function PlayerNotesProvider({ children }: { children: React.ReactNode }) {
  const [byKey, setByKey] = useState<Map<string, PlayerNote>>(() => new Map());
  const [status, setStatus] = useState<NotesApi["status"]>("loading");
  const [drafts, setDrafts] = useState<ReadonlyMap<string, NoteDraft>>(() => new Map());
  const [saving, setSaving] = useState<ReadonlyMap<string, number>>(() => new Map());
  const alive = useRef(true);
  const loadSeq = useRef(0);
  const pendingLoads = useRef(0);

  const reload = useCallback(async () => {
    const seq = ++loadSeq.current;
    pendingLoads.current += 1;
    setStatus((s) => (s === "error" ? "loading" : s));
    try {
      const res = await apiRequest<{ notes: PlayerNote[] }>("GET", "/api/v1/notes");
      if (!alive.current || seq !== loadSeq.current) return;
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setByKey(new Map(res.body.notes.map((n) => [noteKey(n.realm, n.account_id), n])));
      setStatus("ready");
    } catch (e) {
      if (!alive.current || seq !== loadSeq.current) return;
      console.warn("Failed to load player notes", e);
      setStatus("error");
    } finally {
      pendingLoads.current -= 1;
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void reload();
    return () => {
      alive.current = false;
    };
  }, [reload]);

  const send = useCallback(
    async (target: NoteTarget, method: "PUT" | "POST" | "DELETE", suffix: string, body?: unknown): Promise<boolean> => {
      // Queued behind a slow request, this could otherwise run after another account has signed in.
      if (!alive.current) return false;
      try {
        const res = await apiRequest<{ note?: PlayerNote | null }>(
          method, `/api/v1/notes/${target.realm}/${target.account_id}${suffix}`, body
        );
        if (!res.ok) return false;
        if (!alive.current) return true;
        const note = res.body?.note ?? null;
        setByKey((cur) => {
          const next = new Map(cur);
          if (note) next.set(noteKey(target.realm, target.account_id), note);
          else next.delete(noteKey(target.realm, target.account_id));
          return next;
        });
        // A list request still in flight may carry the old note, so fetch the list again.
        if (pendingLoads.current > 0) void reload();
        return true;
      } catch (e) {
        console.warn("Failed to save player note", e);
        return false;
      }
    },
    [reload]
  );

  /** One change per player at a time, so an older answer can never replace a newer one. */
  const queues = useRef(new Map<string, Promise<boolean>>());
  const change = useCallback(
    (...args: Parameters<typeof send>): Promise<boolean> => {
      const key = noteKey(args[0].realm, args[0].account_id);
      const next = (queues.current.get(key) ?? Promise.resolve(true)).then(() => send(...args));
      queues.current.set(key, next);
      const count = (by: number) =>
        setSaving((cur) => {
          const map = new Map(cur);
          const left = (map.get(key) ?? 0) + by;
          if (left > 0) map.set(key, left);
          else map.delete(key);
          return map;
        });
      count(1);
      void next.finally(() => {
        if (queues.current.get(key) === next) queues.current.delete(key);
        if (alive.current) count(-1);
      });
      return next;
    },
    [send]
  );

  const setDraft = useCallback((t: NoteTarget, patch: Partial<NoteDraft>) => {
    const key = noteKey(t.realm, t.account_id);
    setDrafts((cur) => {
      const next = { ...EMPTY_DRAFT, ...cur.get(key), ...patch };
      const map = new Map(cur);
      if (next.text || next.tag) map.set(key, next);
      else map.delete(key);
      return map;
    });
  }, []);
  /** Clear a saved field, unless something else was typed meanwhile. */
  const clearSaved = useCallback((t: NoteTarget, field: keyof NoteDraft, saved: string) => {
    const key = noteKey(t.realm, t.account_id);
    setDrafts((cur) => {
      const draft = cur.get(key);
      if (!draft || draft[field].trim() !== saved) return cur;
      const map = new Map(cur);
      const next = { ...draft, [field]: "" };
      if (next.text || next.tag) map.set(key, next);
      else map.delete(key);
      return map;
    });
  }, []);

  const api = useMemo<NotesApi>(
    () => ({
      notes: [...byKey.values()].sort((a, b) => b.updated_at - a.updated_at),
      status,
      find: (realm, accountId) => (accountId == null ? null : byKey.get(noteKey(realm, accountId)) ?? null),
      reload,
      addTag: async (t, typed) => {
        const ok = await change(t, "PUT", "/tags", { nickname: t.nickname, add: [canonicalTag(typed)] });
        if (ok) clearSaved(t, "tag", typed.trim());
        return ok;
      },
      removeTag: (t, tag) => change(t, "PUT", "/tags", { nickname: t.nickname, remove: [tag] }),
      addEntry: async (t, draft) => {
        const ok = await change(t, "POST", "/entries", { nickname: t.nickname, ...draft });
        if (ok) clearSaved(t, "text", draft.text);
        return ok;
      },
      removeEntry: (t, id) => change(t, "DELETE", `/entries/${encodeURIComponent(id)}`),
      removeNote: (t) => change(t, "DELETE", ""),
      draft: (t) => drafts.get(noteKey(t.realm, t.account_id)) ?? EMPTY_DRAFT,
      setDraft,
      pending: (t) => saving.has(noteKey(t.realm, t.account_id)),
    }),
    [byKey, status, reload, change, clearSaved, drafts, saving, setDraft]
  );
  return <NotesContext.Provider value={api}>{children}</NotesContext.Provider>;
}

export function noteTooltip(note: PlayerNote, lang: Lang): string {
  const latest = note.entries[0]?.text;
  const head = note.tags.map((t) => tagLabel(t, lang)).join(lang === "zh" ? "、" : ", ");
  return [head, latest].filter(Boolean).join(" · ");
}
