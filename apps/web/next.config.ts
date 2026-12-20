import type { NextConfig } from "next";

// Dev-only same-origin API proxy. Inert unless MU_CONTRACT_DEV_API_PROXY is set,
// so production builds are completely unaffected. Lets a local `next dev` on any
// port reach the API without tripping CORS (browser calls /__api/* same-origin,
// Next forwards server-side to the real API).
const devApiProxy = process.env.MU_CONTRACT_DEV_API_PROXY;

const nextConfig: NextConfig = {
  output: "standalone",
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || "",
  poweredByHeader: false,
  experimental: {cpus: 1},
  ...(devApiProxy
    ? {
        async rewrites() {
          return [{ source: "/__api/:path*", destination: `${devApiProxy}/:path*` }];
        },
      }
    : {}),
};

export default nextConfig;
