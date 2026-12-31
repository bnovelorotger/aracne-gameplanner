import LoadingProvider from "@/components/loading-bar";
import type { Metadata, Viewport } from "next";
import Image from "next/image";
import Link from "next/link";
import CatalogView from "@/components/catalog-view";
import { GRID_CANONICAL, GRID_CATALOG, GRID_DATA, GRID_ENRICHMENT_PILOT } from "@/lib/api";
import ProductFrame from "@/components/product-frame";
import RemoteSession from "@/components/remote-session";
import "./globals.css";

export const metadata: Metadata = {
  title: "Aracne",
  description: "Competitive League of Legends data intelligence",
  manifest: "/manifest.webmanifest",
  icons: { icon: "/icons/hilo.svg", apple: "/icons/hilo-180.png" },
  appleWebApp: { capable: true, title: "Aracne", statusBarStyle: "black-translucent" },
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#161619",
};

const links = [
  ["/explorer", "Match Explorer"],
  ...((GRID_CANONICAL || !GRID_DATA) ? [["/draft/preparation", "Gameplanner"]] : []),
  ["/coverage", "Data Coverage"],
  ["/status", "Data Core Status"],
];

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <LoadingProvider>
        <ProductFrame sidebar={
          <aside className="border-b border-[#1b2b3d] bg-[#060b13]/95 px-5 py-5 lg:min-h-screen lg:border-b-0 lg:border-r">
            <Link href="/explorer" className="flex items-center gap-3">
              <Image src="/icons/hilo.svg" width={36} height={36} alt="" unoptimized loading="eager" />
              <span><strong className="block tracking-wide">ARACNE</strong><small className="text-[10px] tracking-[.22em] text-slate-500">INTELLIGENCE</small></span>
            </Link>
            <nav aria-label="Main navigation" className="mt-8 flex flex-wrap gap-2 lg:flex-col">
              {(GRID_ENRICHMENT_PILOT ? links.slice(0, GRID_CANONICAL ? 2 : 1) : links).map(([href, label]) => <Link key={href} href={href} className="whitespace-nowrap rounded-lg px-3 py-2.5 text-sm text-slate-400 transition hover:bg-cyan-400/10 hover:text-cyan-200">{label}</Link>)}
            </nav>
            <RemoteSession />
            {GRID_DATA ? (
              <section aria-label="GRID data attribution" className="mt-5 rounded-xl border border-cyan-400/20 bg-cyan-400/5 p-3 lg:mt-8">
                <Image src="/grid-attribution.png" alt="GRID" width={52} height={33} unoptimized className="h-auto" />
                <p className="mt-2 text-xs font-semibold leading-5 text-cyan-100">Official Riot Esports Data powered by GRID</p>
                <p className="mt-1 text-xs leading-5 text-slate-300">Aracne and any product on it are not endorsed or sponsored by Riot Games or GRID.</p>
              </section>
            ) : (
              <div className="mt-8 hidden rounded-xl border border-amber-400/20 bg-amber-400/5 p-3 lg:block">
                <div className="text-[10px] font-bold tracking-[.18em] text-amber-300">DEMO MODE</div>
                <p className="mt-2 text-xs leading-5 text-slate-400">All visible matches are reproducible synthetic fixtures. No GRID data is stored.</p>
              </div>
            )}
          </aside>
        }>
          {GRID_CATALOG ? <CatalogView>{children}</CatalogView> : children}
        </ProductFrame>
        </LoadingProvider>
      </body>
    </html>
  );
}

