import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Owl Creek Radio frontend. Serves on 5185; proxies /api and /media to the
// FastAPI backend on 8095 so the browser can use same-origin relative URLs in
// dev (the typed API client also honors VITE_API_BASE for non-proxied setups).
const API_TARGET = "http://localhost:8095";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5185,
    strictPort: true,
    proxy: {
      "/api": { target: API_TARGET, changeOrigin: true },
      "/media": { target: API_TARGET, changeOrigin: true },
    },
  },
});
