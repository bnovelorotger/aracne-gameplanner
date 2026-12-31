import { notFound } from "next/navigation";
import { GRID_CANONICAL, GRID_DATA } from "@/lib/api";
import Preparation from "@/components/draft-preparation";
import "./draft.css";
import "./studio.css";

export const metadata = { title: "Aracne · Gameplanner" };

export default function DraftPage() {
  if (GRID_DATA && !GRID_CANONICAL) notFound();
  return <Preparation />;
}
