import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Developer tool: the UI on port 5174 talking to scripts/dev_api_fake.py on port 8001
// (fake Claude, no credits). Start both with the "api-fake" and "web-fake" launch entries.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    strictPort: true,
    proxy: { "/api": "http://127.0.0.1:8001" },
  },
});
