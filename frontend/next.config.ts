import type { NextConfig } from "next";

// Fully static build (out/). On Render it is built into the same web service
// and served by Flask (rag_service/app.py), so pages and API share one origin.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
};

export default nextConfig;
