import type { NextConfig } from "next";

// 서버(FastAPI) 주소. 화면은 항상 상대 경로 /api/... 만 부르고, 여기서 서버로 넘겨 줍니다.
const API_BASE_URL = process.env.API_BASE_URL ?? "http://127.0.0.1:8100";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_BASE_URL}/api/:path*` }];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
