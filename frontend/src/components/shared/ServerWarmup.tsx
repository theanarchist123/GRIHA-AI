"use client";

import { useEffect } from "react";

/** Wakes a sleeping backend as soon as any page opens, before its data is needed. */
export function ServerWarmup() {
  useEffect(() => {
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:10000";
    fetch(`${apiUrl}/health`, { cache: "no-store" }).catch(() => {});
  }, []);
  return null;
}
