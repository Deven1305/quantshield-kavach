// The dashboard talks to the KAVACH server through this server's proxy. The admin token is read here, on the server
// side, from the repository's .env and added to every proxied request: the browser never sees it.
// `npm run dev` serves the source; `npm run start` builds the app and serves the build the same way, for a hosted
// link. A public link (a tunnel or a VM) must be named in KAVACH_PUBLIC_HOSTS, comma-separated (a leading dot, as in
// ".example.org", allows every subdomain); without it only localhost is served, so a stray tunnel cannot reach it.
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, path.resolve(import.meta.dirname, ".."), ["KAVACH_"]);
  const target = env.KAVACH_DASHBOARD_TARGET || "http://127.0.0.1:8080";
  const headers: Record<string, string> = env.KAVACH_ADMIN_TOKEN ? { "kavach-admin": env.KAVACH_ADMIN_TOKEN } : {};
  const proxy = { target, changeOrigin: true, headers };
  const routes = { "/kavach": proxy, "/v2": proxy };
  const hosts = (env.KAVACH_PUBLIC_HOSTS ?? "")
    .split(",")
    .map((h) => h.trim())
    .filter(Boolean);
  const allowedHosts = hosts.length ? hosts : undefined;
  return {
    plugins: [react(), tailwindcss()],
    server: { port: 5173, proxy: routes, allowedHosts },
    // 127.0.0.1 only: the console must never be reachable on the venue's Wi-Fi; the tunnel or HTTPS proxy runs here
    preview: { host: "127.0.0.1", port: 4173, strictPort: true, proxy: routes, allowedHosts },
    build: { chunkSizeWarningLimit: 900 }, // one bundle for a local dashboard: the charts are most of it
  };
});
