import type { NextConfig } from "next";

const e2e = process.env.NEXUS_E2E === "1";
const mode = process.env.NEXT_PUBLIC_NEXUS_DATA_MODE;
const privateBuild = mode === "grid-match-pilot" || mode === "grid-catalog" || mode === "grid-catalog-demo"
  || mode === "grid-enrichment-pilot" || mode === "grid-historical-enrichment" || mode === "grid-canonical-history";
// Same-origin builds call `/api/*` and let the loopback Next server proxy to the loopback API.
// The authenticated remote gateway serves the same paths, so one build works locally and remotely.
const sameOrigin = process.env.NEXT_PUBLIC_API_URL?.startsWith("/") ?? false;
const apiProxy = process.env.NEXUS_API_PROXY_TARGET;
if (apiProxy && !/^http:\/\/127\.0\.0\.1:\d{2,5}$/.test(apiProxy)) {
  throw new Error("NEXUS_API_PROXY_TARGET must be an http://127.0.0.1:<port> origin.");
}
if (sameOrigin && !apiProxy) throw new Error("A same-origin API URL requires NEXUS_API_PROXY_TARGET.");
const nextConfig: NextConfig = {
  output: e2e || privateBuild ? undefined : "standalone",
  poweredByHeader: false,
  // The first catalog query after a cold start can exceed the 30-second default.
  experimental: { proxyTimeout: 120_000 },
  distDir: mode === "grid-catalog" ? ".next-grid-catalog"
    : mode === "grid-catalog-demo" ? ".next-grid-catalog-demo"
    : mode === "grid-match-pilot" ? ".next-grid-pilot"
    : mode === "grid-enrichment-pilot" ? ".next-enrichment-pilot"
    : mode === "grid-historical-enrichment" ? ".next-historical-enrichment"
    : mode === "grid-canonical-history" && process.env.NEXUS_PERF_PREVIEW === "1" ? ".next-perf-preview"
    : mode === "grid-canonical-history" ? (sameOrigin ? ".next-canonical-same-origin" : ".next-canonical-history")
    : mode === "synthetic" && process.env.NEXUS_SHOWCASE === "1" ? ".next-showcase"
    : e2e ? ".next-e2e" : ".next",
  async rewrites() {
    return sameOrigin && apiProxy ? [{ source: "/api/:path*", destination: `${apiProxy}/:path*` }] : [];
  },
  async headers() {
    return [{ source: "/:path*", headers: [{ key: "X-Nexus-Api-Mode", value: sameOrigin ? "same-origin" : "direct" }] }];
  },
};

export default nextConfig;
