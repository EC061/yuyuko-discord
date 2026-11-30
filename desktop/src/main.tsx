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

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RevealWindowOnMount>
      <App />
    </RevealWindowOnMount>
  </React.StrictMode>
);
