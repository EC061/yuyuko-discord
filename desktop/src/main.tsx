import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { applyTheme, loadThemePrefs } from "./lib/themes";
import "./styles.css";

// Apply persisted theme tokens before first paint to avoid a flash of the default palette.
applyTheme(loadThemePrefs());

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
