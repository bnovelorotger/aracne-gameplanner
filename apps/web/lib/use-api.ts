"use client";

import { useLoading } from "@/components/loading-bar";

import { useEffect, useState } from "react";
import { fetchApi } from "./api";

type ApiResult<T> =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "success"; data: T };

export function useApi<T>(path: string | null): ApiResult<T> {
  const [response, setResponse] = useState<{ path: string; result: ApiResult<T> }>();

  useLoading(path !== null && response?.path !== path);
  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    fetchApi<T>(path, controller.signal).then(data => {
      if (!controller.signal.aborted) {
        setResponse({ path, result: { status: "success", data } });
      }
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        const message = error instanceof Error ? error.message : "Request failed.";
        setResponse({ path, result: { status: "error", message } });
      }
    });
    return () => controller.abort();
  }, [path]);

  return response?.path === path ? response.result : { status: "loading" };
}
