import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 개발 서버에서도 운영(nginx)과 같이 /api 를 백엔드로 프록시한다 → CORS 불필요
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8000" } },
});
