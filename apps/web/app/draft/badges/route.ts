import { readFile } from "node:fs/promises";
import { join } from "node:path";

export const dynamic = "force-dynamic";

export async function GET() {
  const headers = { "Cache-Control": "private, no-store", "Content-Type": "application/json" };
  if (process.env.NEXT_PUBLIC_NEXUS_DATA_MODE !== "grid-canonical-history")
    return new Response(null, { status: 404, headers });
  try {
    const file = join(/* turbopackIgnore: true */ process.cwd(), ".draft-badges", "manifest.json");
    return new Response(await readFile(file, "utf8"), { headers });
  } catch {
    return Response.json([], { headers });
  }
}
