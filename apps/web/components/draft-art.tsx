"use client";

import Image from "next/image";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { GRID_CANONICAL } from "@/lib/api";
import { bindBadges, type Badge } from "@/lib/draft-badges";
import type { Options } from "@/lib/draft";
import pack from "@/lib/portraits.json";

const names: Record<string, string> = pack.names;

export function Portrait({ name }: { name: string }) {
  const [failed, fail] = useState("");
  const key = name.toLowerCase();
  const slug = Object.hasOwn(names, key) ? names[key] : undefined;
  if (process.env.NEXT_PUBLIC_ARACNE_CONTAINER === "1" || !slug || failed === slug)
    return (
      <span aria-hidden="true" className="portrait substitute">
        {name.slice(0, 2).toUpperCase()}
      </span>
    );
  return (
    <Image
      alt=""
      className="portrait"
      width={80}
      height={80}
      unoptimized
      src={`/portraits/${pack.version}/${slug}.png`}
      onError={() => fail(slug)}
    />
  );
}

export function teamInitials(name: string) {
  const parts = name.trim().split(/\s+/);
  const initials = (
    parts.length === 1
      ? name.slice(0, 3)
      : parts
          .slice(0, 3)
          .map((p) => p[0])
          .join("")
  ).toUpperCase();
  return initials;
}

const BadgeContext = createContext(new Map<string, Badge>());

export function TeamBadges({ options, children }: { options: Options; children: ReactNode }) {
  const [catalog, setCatalog] = useState<Badge[]>([]);
  useEffect(() => {
    if (process.env.NEXT_PUBLIC_ARACNE_CONTAINER === "1" || !GRID_CANONICAL || options.origin !== "real") return;
    const controller = new AbortController();
    fetch("/draft/badges", { cache: "no-store", signal: controller.signal })
      .then((response) => (response.ok ? response.json() : []))
      .then((data) => {
        if (Array.isArray(data) && !controller.signal.aborted)
          setCatalog(data.filter((item) => typeof item?.name === "string" && typeof item.image === "string"));
      })
      .catch(() => {}); // Optional local artwork. Keep monograms available offline.
    return () => controller.abort();
  }, [options.origin]);
  const badges = useMemo(
    () =>
      bindBadges(
        options.origin,
        options.editions.flatMap((e) =>
          e.teams.map(({ id, name }) => ({ id, name, competition: e.competition, year: e.calendar_year })),
        ),
        catalog,
      ),
    [options, catalog],
  );
  return <BadgeContext.Provider value={badges}>{children}</BadgeContext.Provider>;
}

export function Crest({ name, teamId }: { name: string; teamId?: string }) {
  const badges = useContext(BadgeContext);
  const badge = teamId && badges.get(teamId);
  const [failed, fail] = useState("");
  if (badge && badge.image !== failed)
    return (
      <Image
        alt=""
        width={52}
        height={52}
        className="team-crest"
        unoptimized
        data-light={badge.light}
        src={badge.image}
        onError={() => fail(badge.image)}
      />
    );
  const initials = teamInitials(name);

  return (
    <svg viewBox="0 0 52 56" className="team-crest" aria-hidden="true">
      <path
        fill="var(--raised)"
        stroke="currentColor"
        strokeWidth="2"
        d="M3 9 26 2l23 7v21q-3 13-23 23Q6 43 3 30Z"
      />
      <path fill="currentColor" d="M14 11h24l-12 5zM18 38h16l-8 7z" />
      <text
        x="26"
        y="33"
        fill="white"
        textAnchor="middle"
        fontSize={initials.length > 2 ? 14 : 18}
        fontWeight="800"
      >
        {initials}
      </text>
    </svg>
  );
}

const marks: Record<string, string> = {
  TOP: "M3 20V3h17l-5 5H8v7z M12 12h8v8h-8z",
  MID: "M2 17 17 2h5v5L7 22H2z M2 2h9L2 11zm20 20h-9l9-9z",
  BOTTOM: "M21 4v17H4l5-5h7V9z M4 4h8v8H4z",
  JUNGLE: "M2 5l7 6L6 1q8 6 8 16l-2 6-7-8zm12 4 5-8-2 9 6-5-6 12z",
  SUPPORT: "M12 2l4 4-4 4-4-4z M1 6l9 5-3 6-2-5zm22 0-9 5 3 6 2-5zM12 12l3 7-3 4-3-4z",
};
export function Lane({ role, main = false }: { role: string; main?: boolean }) {
  return (
    <svg
      role="img"
      aria-label={role + (main ? " · Most frequent" : "")}
      data-main={main}
      className="lane-icon"
      viewBox="0 0 24 24"
      fill="currentColor"
    >
      <title>{role}</title>
      <path d={marks[role]} />
    </svg>
  );
}
