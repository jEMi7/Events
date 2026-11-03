import { queryOptions, useQuery } from "@tanstack/react-query";

import { api, signedOutUrl } from "@/lib/api";

export type Role = "director" | "agent";

export type Me = {
  id: string;
  cc_user_id: number | null;
  email: string;
  full_name: string;
  role: Role;
  status: string;
};

/** Who is signed in, from the session cookie. Nobody signs in here: see /signed-out. */
export const meQuery = queryOptions({
  queryKey: ["me"],
  queryFn: () => api<Me>("auth/me/"),
  staleTime: 5 * 60 * 1000,
});

export function useMe() {
  const query = useQuery(meQuery);
  return { ...query, isDirector: query.data?.role === "director" };
}

export function useAuthConfig() {
  return useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api<{ sign_in_url: string }>("auth/config/"),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export async function signOut() {
  try {
    await api("auth/logout/", { method: "POST" });
  } finally {
    window.location.assign(signedOutUrl());
  }
}
