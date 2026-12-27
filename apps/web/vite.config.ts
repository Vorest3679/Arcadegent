import path from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const srcDir = fileURLToPath(new URL("./src", import.meta.url));
const backendProxyTarget = process.env.BACKEND_PROXY_TARGET || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(srcDir)
    }
  },
  server: {
    host: process.env.VITE_DEV_HOST || "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: backendProxyTarget,
        changeOrigin: true
      },
      "/health": {
        target: backendProxyTarget,
        changeOrigin: true
      },
      "/llms.txt": {
        target: backendProxyTarget,
        changeOrigin: true
      },
      "/agents.txt": {
        target: backendProxyTarget,
        changeOrigin: true
      },
      "/map-tiles": {
        target: "https://tiles.openfreemap.org",
        changeOrigin: true,
        rewrite: (requestPath) => requestPath.replace(/^\/map-tiles/, "")
      }
    }
  }
});
