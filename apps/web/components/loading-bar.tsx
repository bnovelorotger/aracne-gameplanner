"use client";

import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
  type Dispatch,
  type SetStateAction,
} from "react";

const Pending = createContext<Dispatch<SetStateAction<number>> | null>(null);
const Busy = createContext(false);

// Count mounted consumers, including overlapping reads. Replacements and
// cancellations release their slot even if an old response never arrives.
export function useLoading(active: boolean) {
  const update = useContext(Pending);
  useEffect(() => {
    if (!active || !update) return;
    update((n) => n + 1);
    return () => update((n) => n - 1);
  }, [active, update]);
}

export function LoadingBar() {
  return <span className="nexus-loading" role="progressbar" aria-label="Loading Aracne" />;
}

export function DialogLoading() {
  return useContext(Busy) ? <LoadingBar /> : null;
}

export default function LoadingProvider({ children }: { children: ReactNode }) {
  const [pending, update] = useState(0);
  return (
    <Pending.Provider value={update}>
      <Busy.Provider value={pending > 0}>
        {pending > 0 && <LoadingBar />}
        {children}
      </Busy.Provider>
    </Pending.Provider>
  );
}
