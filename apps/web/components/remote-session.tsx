"use client";

import { useSyncExternalStore } from "react";

const subscribe = () => () => {};

// The authenticated gateway serves Nexus over HTTPS. Local loopback access has no remote session.
export default function RemoteSession() {
  const remote = useSyncExternalStore(subscribe, () => window.location.protocol === "https:", () => false);
  if (!remote) return null;
  return (
    <form method="post" action="/auth/logout" className="mt-4 lg:mt-6">
      <button
        type="submit"
        className="min-h-11 w-full rounded-lg border border-[#1b2b3d] px-3 py-2.5 text-left text-sm text-slate-300 transition hover:border-cyan-400/40 hover:text-cyan-200"
      >
        Sign out
      </button>
    </form>
  );
}
