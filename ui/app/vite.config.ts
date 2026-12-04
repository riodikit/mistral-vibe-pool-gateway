import { defineConfig } from "vite"
import react from "@vitejs/plugin-react"

export default defineConfig({
  base: "/app/",
  plugins: [react()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    assetsDir: "assets",
    sourcemap: false,
    target: "es2020",
  },
  server: {
    // dev only: the panel's JSON API lives on the python server
    proxy: {
      "/api": "http://127.0.0.1:8789",
    },
  },
})
