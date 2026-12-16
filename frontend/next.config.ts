import type { NextConfig } from "next";

// The browser only talks to this server; API calls are proxied to the backend, so no CORS is involved.
// BACKEND_URL is read at build time (the Dockerfile sets it to the compose service).
const backend = process.env.BACKEND_URL || "http://localhost:8000";
// Bodies over this are cut off by the proxy and the request hangs, so the upload form refuses them first.
const PROXY_LIMIT_MB = 25;

const config: NextConfig = {
  env: { NEXT_PUBLIC_UPLOAD_LIMIT_MB: String(PROXY_LIMIT_MB - 1) }, // leave room for the multipart wrapper
  async rewrites() {
    return [
      { source: "/api/v1/:path*", destination: `${backend}/api/v1/:path*` },
      { source: "/health", destination: `${backend}/health` },
      { source: "/favicon.ico", destination: "/icon.svg" }, // browsers ask for this path even when the page names an icon
    ];
  },
  experimental: {
    proxyTimeout: 600_000, // local LLM answers can take minutes on CPU
    proxyClientMaxBodySize: `${PROXY_LIMIT_MB}mb`, // keep MAX_UPLOAD_MB in .env below this
  },
};
export default config;
