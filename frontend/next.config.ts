import path from "path";
import type { NextConfig } from "next";

const isDev = process.env.NODE_ENV === "development";

const nextConfig: NextConfig = {
  output: "export",
  // Pin the workspace root so stray lockfiles in parent dirs are ignored.
  outputFileTracingRoot: path.join(__dirname),
  trailingSlash: false,
  images: { unoptimized: true },
  // Dev-only: proxy API calls to the FastAPI backend. Rewrites are not applied
  // to the static export (in production FastAPI serves both on one origin).
  ...(isDev
    ? {
        async rewrites() {
          return [{ source: "/api/:path*", destination: "http://localhost:8000/api/:path*" }];
        },
      }
    : {}),
};

export default nextConfig;
