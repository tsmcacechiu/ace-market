/** Who is signed in (plan/auth/SKILL.md §5). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, type User } from "./api";

export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: 5 * 60_000, retry: 2 });
}

/** Approved users (and admins) may see 策略一. */
export const canViewStrategy = (user: User | null | undefined) => user?.status === "active";
export const isAdmin = (user: User | null | undefined) => canViewStrategy(user) && user?.role === "admin";

/**
 * After signing in or out every cached response may be wrong (策略一 data, `regime` on the
 * boards), so drop them all and let the pages on screen fetch again.
 */
export function useResetAfterAuth() {
  const qc = useQueryClient();
  return useCallback(() => qc.resetQueries(), [qc]);
}

export function useLogout() {
  const reset = useResetAfterAuth();
  return useCallback(async () => {
    await api.logout();
    await reset();
  }, [reset]);
}
