import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "standalone", // small Docker image: server.js plus only the files it needs
  // Keep a visited or intent-prefetched page in the browser for 30 s, so going back to it, or
  // clicking a link you just pointed at, shows it at once instead of waiting on a server render.
  // Server actions that revalidate clear it, so a page never shows a write as undone.
  experimental: { staleTimes: { dynamic: 30, static: 30 } },
  // Clickjacking and sniffing defences. A script-src CSP needs per-request nonces for Next's
  // inline scripts (proxy.ts); until then the CSP only stops framing, <base> and plugins.
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          {
            key: "Content-Security-Policy",
            value: "frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self' https://auth.uber.com",
          },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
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
