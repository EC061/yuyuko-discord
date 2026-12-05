import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "127.0.0.1",
  },
  envPrefix: ["VITE_", "TAURI_"],
  build: {
    // The Tauri app loads its bundle from local disk, so chunk size is a startup/caching concern rather
    // than a network one. Split the stable vendor code and the large static data / rarely opened views
    // into their own chunks; the biggest one left is the comment bank (~1 MB of static text lines).
    chunkSizeWarningLimit: 1100,
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (id.includes("/src/lib/commentBank/")) return "comment-bank";
          if (id.includes("/src/components/admin/") || id.includes("/src/components/AdminView")) return "admin";
          if (id.includes("/src/components/festive/")) return "festive";
          if (/node_modules\/(react|react-dom|scheduler)\//.test(id)) return "react";
          if (id.includes("node_modules")) return "vendor";
          return undefined;
        },
      },
    },
  },
});
