"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { withMatchSearch } from "@/lib/match-search";

export default function ExplorerBackLink() {
  const search = useSearchParams().toString();
  return <Link href={withMatchSearch("/explorer", search)} className="text-sm text-cyan-300">← Match Explorer</Link>;
}
