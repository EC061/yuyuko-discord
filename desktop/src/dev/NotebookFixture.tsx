import React, { useEffect } from "react";
import { NotebookView } from "../components/NotebookView";
import { PlayerNotesProvider } from "../lib/playerNotes";
import { applyTheme } from "../lib/themes";

/** Dev-only: `?fixture=notebook&lang=en&mode=dark`. Data comes from the configured API (or a stubbed request). */
export const NotebookFixture: React.FC = () => {
  const params = new URLSearchParams(window.location.search);
  const mode = params.get("mode") === "dark" ? "dark" : "light";
  useEffect(() => {
    applyTheme({ theme: "porcelain", mode });
  }, [mode]);
  return (
    <div className="h-screen flex overflow-hidden bg-[var(--bg-app)]">
      <aside className="w-48 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)]" />
      <main className="flex-1 min-w-0 h-full overflow-hidden">
        <PlayerNotesProvider>
          <NotebookView lang={params.get("lang") === "en" ? "en" : "zh"} />
        </PlayerNotesProvider>
      </main>
    </div>
  );
};
