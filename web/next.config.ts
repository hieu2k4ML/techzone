import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  // build gọn để chạy trong Docker (web/Dockerfile): .next/standalone chứa server.js + node_modules cần thiết
  output: "standalone",
  poweredByHeader: false,
};

export default nextConfig;
