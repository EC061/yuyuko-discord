import React, { useEffect } from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { applyTheme, loadThemePrefs } from "./lib/themes";
import { revealMainWindow } from "./lib/bridge";
import "@fontsource-variable/inter";
import "@fontsource-variable/jetbrains-mono";
import "./styles.css";

// Apply persisted theme tokens before first paint to avoid a flash of the default palette.
applyTheme(loadThemePrefs());

/**
 * The main window is created hidden (tauri.conf.json) and the window-state plugin restores its saved
 * position/size first; reveal it only after React has committed the first frame so it never flashes.
 */
const RevealWindowOnMount: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  useEffect(() => {
    void revealMainWindow().catch((e) => console.warn("Failed to reveal main window", e));
  }, []);
  return <>{children}</>;
};

async function mount() {
  const root = ReactDOM.createRoot(document.getElementById("root")!);
  if (new URLSearchParams(window.location.search).get("view") === "mini") {
    const { MiniView } = await import("./components/MiniView");
    root.render(
      <React.StrictMode>
        <MiniView />
      </React.StrictMode>
    );
    return;
  }
  const fixture = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("fixture") : null;
  if (fixture === "radar") {
    const { RadarFixture } = await import("./dev/RadarFixture");
    root.render(
      <React.StrictMode>
        <RadarFixture />
      </React.StrictMode>
    );
    return;
  }
  if (fixture === "recap") {
    const { RecapFixture } = await import("./dev/RecapFixture");
    root.render(
      <React.StrictMode>
        <RecapFixture />
      </React.StrictMode>
    );
    return;
  }
  if (fixture === "notebook") {
    const { NotebookFixture } = await import("./dev/NotebookFixture");
    root.render(
      <React.StrictMode>
        <NotebookFixture />
      </React.StrictMode>
    );
    return;
  }
  if (fixture === "postgame") {
    const { PostGameFixture } = await import("./dev/PostGameFixture");
    root.render(
      <React.StrictMode>
        <PostGameFixture />
      </React.StrictMode>
    );
    return;
  }
  root.render(
    <React.StrictMode>
      <RevealWindowOnMount>
        <App />
      </RevealWindowOnMount>
    </React.StrictMode>
  );
}

void mount();
