import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production builds are a static export (frontend/out/) served by FastAPI on the same origin.
// `next dev` has no backend of its own, so it proxies /api to the FastAPI server on :8000.
// Rewrites are not supported by static exports, so they are only added in the dev phase.
// Override the backend with API_PROXY_TARGET, e.g. API_PROXY_TARGET=http://localhost:8011 npm run dev
export default function config(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER) {
    return {
      async rewrites() {
        return [{ source: "/api/:path*", destination: `${process.env.API_PROXY_TARGET ?? "http://localhost:8000"}/api/:path*` }];
      },
    };
  }
  return { output: "export", images: { unoptimized: true } };
}
