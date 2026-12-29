import { useCallback, useEffect, useRef, useState } from "react";
import type { MiniPayload } from "../types/live";
import { closeMiniWindow, listenMiniWindow, openMiniWindow, sendToMini, setMiniLocked } from "./bridge";

export interface MiniControls {
  open: boolean;
  locked: boolean;
  onToggle: () => void;
  onToggleLock: () => void;
}

/** The overlay window, kept in step with what really happens to it. Closes when `enabled` turns off. */
export function useMiniWindow(enabled: boolean, content: Omit<MiniPayload, "locked">): MiniControls {
  const [open, setOpen] = useState(false);
  const [locked, setLocked] = useState(false);
  const { lang, view, event } = content;
  const latest = useRef<MiniPayload>({ lang, view, event, locked });
  latest.current = { lang, view, event, locked };

  const send = useCallback(() => void sendToMini(latest.current).catch(() => undefined), []);

  useEffect(() => {
    let stop: (() => void) | null = null;
    let gone = false;
    const closed = () => {
      setOpen(false);
      setLocked(false);
    };
    listenMiniWindow(send, closed)
      .then((off) => {
        if (gone) off();
        else stop = off;
      })
      .catch((e) => console.warn("Failed to follow the overlay window", e));
    return () => {
      gone = true;
      stop?.();
    };
  }, [send]);

  useEffect(() => {
    if (open) send();
  }, [open, locked, lang, view, event, send]);

  useEffect(() => {
    if (enabled) return;
    setOpen(false);
    setLocked(false);
    void closeMiniWindow().catch(() => undefined);
  }, [enabled]);

  const onToggle = useCallback(async () => {
    try {
      if (open) await closeMiniWindow();
      else await openMiniWindow();
      setLocked(false);
      setOpen(!open);
    } catch (e) {
      console.warn("Failed to toggle the overlay", e);
    }
  }, [open]);

  const onToggleLock = useCallback(async () => {
    try {
      await setMiniLocked(!locked);
      setLocked(!locked);
    } catch (e) {
      console.warn("Failed to lock the overlay", e);
    }
  }, [locked]);

  return { open, locked, onToggle: () => void onToggle(), onToggleLock: () => void onToggleLock() };
}
