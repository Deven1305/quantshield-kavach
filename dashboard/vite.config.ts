// The dashboard talks to the KAVACH server through this dev server's proxy. The admin token is read here, on the
// server side, from the repository's .env and added to every proxied request: the browser never sees it.
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, path.resolve(import.meta.dirname, ".."), ["KAVACH_"]);
  const target = env.KAVACH_DASHBOARD_TARGET || "http://127.0.0.1:8080";
  const headers: Record<string, string> = env.KAVACH_ADMIN_TOKEN ? { "kavach-admin": env.KAVACH_ADMIN_TOKEN } : {};
  const proxy = { target, changeOrigin: true, headers };
  return {
    plugins: [react(), tailwindcss()],
    server: { port: 5173, proxy: { "/kavach": proxy, "/v2": proxy } },
    build: { chunkSizeWarningLimit: 900 }, // one bundle for a local dashboard: the charts are most of it
  };
});
