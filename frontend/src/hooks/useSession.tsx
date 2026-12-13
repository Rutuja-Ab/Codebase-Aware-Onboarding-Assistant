import { createContext, useContext, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { buildGithubLoginUrl, fetchMe, logout, type UserSummary } from "../api/client";

interface SessionContextValue {
  user: UserSummary | null;
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  refetchSession: () => Promise<unknown>;
  signOut: () => Promise<void>;
  isSigningOut: boolean;
  getLoginUrl: (returnTo?: string) => string;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const meQuery = useQuery({
    queryKey: ["session", "me"],
    queryFn: ({ signal }) => fetchMe(signal),
    retry: false,
    staleTime: 30_000,
  });

  const logoutMutation = useMutation({
    mutationFn: () => logout(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["session"] });
      await queryClient.invalidateQueries({ queryKey: ["usage"] });
    },
  });

  const value: SessionContextValue = {
    user: meQuery.data?.user ?? null,
    isLoading: meQuery.isLoading,
    isError: meQuery.isError,
    error: meQuery.error,
    refetchSession: () => meQuery.refetch(),
    signOut: () => logoutMutation.mutateAsync(),
    isSigningOut: logoutMutation.isPending,
    getLoginUrl: buildGithubLoginUrl,
  };

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const ctx = useContext(SessionContext);
  if (!ctx) {
    throw new Error("useSession must be used inside SessionProvider");
  }
  return ctx;
}
