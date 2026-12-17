const backend = process.env.BACKEND_URL || "http://127.0.0.1:8000";
const isExport = process.env.NEXT_OUTPUT === "export";

/** Two deployment modes:
 *  - server (default): `next start` proxies /api/* and /ws to BACKEND_URL (browser only talks to this origin).
 *  - export (NEXT_OUTPUT=export): static export; serve it from the FastAPI backend (same origin) or any static host.
 */
const config = isExport
  ? { output: "export", images: { unoptimized: true } }
  : {
      async rewrites() {
        return [
          { source: "/api/:path*", destination: `${backend}/api/:path*` },
          { source: "/health", destination: `${backend}/health` },
          { source: "/ws", destination: `${backend}/ws` },
        ];
      },
    };

export default config;
