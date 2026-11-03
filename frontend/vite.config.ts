import tailwindcss from "@tailwindcss/vite";
import { tanstackRouter } from "@tanstack/router-plugin/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import tsconfigPaths from "vite-tsconfig-paths";

// A static single-page app. In production nginx serves dist/ and proxies /api
// to Django on the same domain; in development Vite does the proxying.
export default defineConfig({
  plugins: [
    tanstackRouter({ target: "react", autoCodeSplitting: true }),
    react(),
    tailwindcss(),
    tsconfigPaths(),
  ],
  server: {
    port: 8080,
    strictPort: true,
    proxy: {
      "/api": { target: process.env["EVENTS_API_PROXY"] ?? "http://127.0.0.1:8000" },
    },
  },
});
