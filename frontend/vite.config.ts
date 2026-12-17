import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const runtime = globalThis as unknown as { process?: { env?: Record<string, string | undefined> } };
const apiOrigin = runtime.process?.env?.STANLEY_API_ORIGIN ?? "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  // Import assets explicitly; never copy arbitrary files from a local public/ directory.
  publicDir: false,
  build: {
    rolldownOptions: {
      output: {
        // Coalesce small shared chunks so the desktop app doesn't issue a
        // separate localhost request for each icon or shared control.
        codeSplitting: {
          groups: [
            { name: "icons", test: /[\\/]lucide-react[\\/]/, minShareCount: 2 },
            { name: "studio", test: /[\\/]src[\\/]/, minShareCount: 2, includeDependenciesRecursively: false },
          ],
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: false,
    proxy: {
      "/api": {
        target: apiOrigin,
        changeOrigin: false,
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    css: true,
  },
});
