import { NextRequest } from "next/server";

// Server-side proxy: the browser never sees the API key; it is added here.
const BACKEND = process.env.BACKEND_URL || "http://localhost:8000";
const ALLOWED = ["documents", "search", "settings", "verify"];

async function handler(req: NextRequest, { params }: { params: { path: string[] } }) {
  const parts = params.path;
  if (!ALLOWED.includes(parts[0]) || parts.some((p) => p === ".." || p === "." || p.includes("\\"))) {
    return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
  }
  const url = `${BACKEND}/${parts.map(encodeURIComponent).join("/")}${req.nextUrl.search}`;
  const headers = new Headers({ "x-api-key": process.env.API_KEY || "" });
  const ct = req.headers.get("content-type");
  if (ct) headers.set("content-type", ct);
  const init: any = { method: req.method, headers, cache: "no-store" };
  if (!["GET", "HEAD"].includes(req.method)) {
    init.body = req.body;
    init.duplex = "half";
  }
  try {
    const r = await fetch(url, init);
    return new Response(r.body, {
      status: r.status,
      headers: { "content-type": r.headers.get("content-type") || "application/json" },
    });
  } catch {
    return new Response(JSON.stringify({ detail: "backend unreachable" }), { status: 502 });
  }
}

export const dynamic = "force-dynamic";
export { handler as GET, handler as POST, handler as PATCH, handler as PUT, handler as DELETE };
