"use client";

import Image from "next/image";
import { usePathname } from "next/navigation";
import { GRID_CANONICAL } from "@/lib/api";

export default function ProductFrame({
  sidebar,
  children,
}: {
  sidebar: React.ReactNode;
  children: React.ReactNode;
}) {
  const draft = usePathname().startsWith("/draft/");
  if (!draft)
    return (
      <div className="grid-lines min-h-screen lg:grid lg:grid-cols-[245px_1fr]">
        {sidebar}
        <main className="min-w-0">{children}</main>
      </div>
    );
  return (
    <div className="studio">
      <header className="studio-bar">
        <div className="studio-brand">
          <Image src="/icons/hilo.svg" width={36} height={36} alt="" unoptimized loading="eager" />
          ARACNE <span>Gameplanner</span>
        </div>
        {GRID_CANONICAL ? (
          <div className="studio-source">
            <Image src="/grid-attribution.png" alt="GRID" width={42} height={27} unoptimized />
            <div>
              <small>Official Riot Esports Data powered by GRID</small>
              <small>Aracne and any product on it are not endorsed or sponsored by Riot Games or GRID.</small>
            </div>
          </div>
        ) : (
          <strong>DEMO · Synthetic draft overlay</strong>
        )}
      </header>
      <main>{children}</main>
      <footer>
        {GRID_CANONICAL
          ? "Aracne was created under Riot Games’ Legal Jibber Jabber policy using assets owned by Riot Games. Riot Games does not endorse or sponsor this project."
          : "Synthetic practice data only. No GRID history."}
      </footer>
    </div>
  );
}
