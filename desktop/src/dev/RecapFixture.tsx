import React, { useEffect, useState } from "react";
import { RecapView, type RecapPlace } from "../components/RecapView";
import { applyTheme } from "../lib/themes";

/** Dev-only: `?fixture=recap&lang=en&mode=dark`. Data comes from the configured API (or a stubbed request). */
export const RecapFixture: React.FC = () => {
  const params = new URLSearchParams(window.location.search);
  const mode = params.get("mode") === "dark" ? "dark" : "light";
  const [place, setPlace] = useState<RecapPlace>({ days: Number(params.get("days")) || 7, date: params.get("date"), mode: params.get("battles") === "ranked" ? "ranked" : "random" });
  useEffect(() => {
    applyTheme({ theme: "porcelain", mode });
  }, [mode]);
  return (
    <div className="h-screen flex overflow-hidden bg-[var(--bg-app)]">
      <aside className="w-48 shrink-0 border-r border-[var(--border-color)] bg-[var(--bg-card)]" />
      <main className="flex-1 min-w-0 h-full overflow-hidden">
        <RecapView lang={params.get("lang") === "en" ? "en" : "zh"} place={place} onChangePlace={setPlace} onOpenMatch={() => undefined} />
      </main>
    </div>
  );
};
