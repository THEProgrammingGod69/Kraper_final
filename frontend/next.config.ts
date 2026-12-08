import type { NextConfig } from "next";

// Fully static build (out/): deployed as a Render Static Site, so the frontend
// never cold-starts. Every page talks to the Flask API from the browser.
const nextConfig: NextConfig = {
  output: "export",
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
};

export default nextConfig;
