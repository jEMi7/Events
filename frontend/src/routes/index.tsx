import { createFileRoute, redirect } from "@tanstack/react-router";

import { meQuery } from "@/hooks/use-auth";
import { ApiError } from "@/lib/api";

/** There is no sign-in page: "/" sends people to their home, or to /signed-out. */
export const Route = createFileRoute("/")({
  beforeLoad: async ({ context }) => {
    try {
      const me = await context.queryClient.ensureQueryData(meQuery);
      throw redirect({ to: me.role === "director" ? "/dashboard" : "/my-calls" });
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) {
        throw redirect({ to: "/signed-out", search: { reason: "signed_out" } });
      }
      throw error;
    }
  },
});
