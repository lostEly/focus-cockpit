import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const parsedDevPort = Number(process.env.VITE_DEV_PORT);
const devPort =
  Number.isInteger(parsedDevPort) && parsedDevPort > 0 && parsedDevPort <= 65535
    ? parsedDevPort
    : 1420;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  server: {
    port: devPort,
    strictPort: true,
    host: "127.0.0.1",
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
  envPrefix: ["VITE_", "TAURI_ENV_"],
  test: {
    environment: "jsdom",
    globals: true,
    clearMocks: true,
  },
});
