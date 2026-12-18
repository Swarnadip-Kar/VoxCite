import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Allow phones/other devices on the same Wi-Fi to load dev resources
  // (default blocks cross-origin dev assets -> page loads but never hydrates).
  allowedDevOrigins: ["192.168.*.*"],
  cacheComponents: true,
  partialPrefetching: true,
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
