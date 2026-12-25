import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Aether is a second document, served from /aether/.
 *
 * In production the API mounts it as static files, so /aether/ is Aether's own
 * index.html. Vite's dev server has no such mount: /aether/ misses the public
 * files (Vite serves files, not directory indexes) and falls through to the SPA
 * fallback, which hands the frame Aurora's index.html — the Aether tab ends up
 * framing Aurora inside Aurora. Rewriting the directory request to the index
 * file lets Vite's own public middleware serve it, so 5173 and 8788 behave the
 * same without touching the bundled build.
 */
function aetherDocument(): Plugin {
  return {
    name: "aurora-aether-document",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use((req, _res, next) => {
        // Structural typing: the config needs no @types/node just for this.
        const request = req as { url?: string };
        const path = (request.url || "").split("?")[0].replace(/\/+$/, "");
        if (path === "/aether") request.url = "/aether/index.html";
        next();
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), aetherDocument()],
  build: {
    outDir: "dist",
    sourcemap: false,
    target: "es2020",
    chunkSizeWarningLimit: 700,
  },
  server: {
    port: 5173,
    host: "127.0.0.1",
    proxy: {
      "/api": "http://127.0.0.1:8788",
    },
  },
});
