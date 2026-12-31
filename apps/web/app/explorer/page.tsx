import { LoadingBar } from "@/components/loading-bar";
import { Suspense } from "react";
import MatchExplorer from "@/components/match-explorer";
import EnrichmentExplorer from "@/components/enrichment-explorer";
import { GRID_ENRICHMENT_PILOT } from "@/lib/api";

export default function Home() {
  if (GRID_ENRICHMENT_PILOT) return <EnrichmentExplorer />;
  return (
    <Suspense fallback={<><LoadingBar /><p role="status" className="p-7">Loading Match Explorer…</p></>}>
      <MatchExplorer />
    </Suspense>
  );
}

