import { redirect } from "next/navigation";
import { GRID_CANONICAL, GRID_DATA } from "@/lib/api";

export default function Home() {
  redirect(GRID_DATA && !GRID_CANONICAL ? "/explorer" : "/draft/preparation");
}
