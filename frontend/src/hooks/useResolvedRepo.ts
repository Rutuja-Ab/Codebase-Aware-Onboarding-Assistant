import { useQuery } from "@tanstack/react-query";
import { useParams } from "react-router-dom";
import {
  fetchRepoDetail,
  fetchSampleRepo,
  type RepositorySummary,
  type SampleRepoResponse,
} from "../api/client";
import { useSession } from "../hooks/useSession";

export interface ResolvedWorkspaceRepo {
  repoId: string | null;
  slug: string;
  indexedSha: string | null;
  status: string | null;
  filesCount: number | null;
  chunksCount: number | null;
  lastIndexedAt: string | null;
  isSampleMode: boolean;
  canMutate: boolean;
  repoDetail: RepositorySummary | null;
  sampleDetail: SampleRepoResponse | null;
  isLoading: boolean;
  isError: boolean;
  error: unknown;
  refetch: () => Promise<unknown>;
}

export function useResolvedRepo(isSampleRoute: boolean): ResolvedWorkspaceRepo {
  const { id: paramRepoId } = useParams<{ id: string }>();
  const { user } = useSession();

  const sampleQuery = useQuery({
    queryKey: ["sample-repo"],
    queryFn: ({ signal }) => fetchSampleRepo(signal),
    enabled: isSampleRoute,
    retry: false,
    staleTime: 60_000,
  });

  const resolvedId = isSampleRoute ? (sampleQuery.data?.id ?? null) : (paramRepoId ?? null);

  const repoQuery = useQuery({
    queryKey: ["repo", resolvedId],
    queryFn: ({ signal }) => fetchRepoDetail(resolvedId!, signal),
    enabled: Boolean(!isSampleRoute && resolvedId),
    retry: false,
    staleTime: 30_000,
  });

  if (isSampleRoute) {
    const sample = sampleQuery.data ?? null;
    return {
      repoId: sample?.id ?? null,
      slug: sample ? `${sample.github_owner}/${sample.github_name}` : "sample repository",
      indexedSha: sample?.indexed_sha ?? null,
      status: sample?.status ?? null,
      filesCount: null,
      chunksCount: null,
      lastIndexedAt: null,
      isSampleMode: true,
      canMutate: false,
      repoDetail: null,
      sampleDetail: sample,
      isLoading: sampleQuery.isLoading,
      isError: sampleQuery.isError,
      error: sampleQuery.error,
      refetch: () => sampleQuery.refetch(),
    };
  }

  const repo = repoQuery.data ?? null;
  const isSampleRepo = repo?.is_sample ?? false;
  return {
    repoId: resolvedId,
    slug: repo ? `${repo.github_owner}/${repo.github_name}` : (resolvedId ?? ""),
    indexedSha: repo?.indexed_sha ?? null,
    status: repo?.status ?? null,
    filesCount: repo ? repo.counts.files : null,
    chunksCount: repo ? repo.counts.chunks : null,
    lastIndexedAt: repo?.last_indexed_at ?? null,
    isSampleMode: isSampleRepo || !user,
    canMutate: Boolean(repo && !repo.is_sample && user),
    repoDetail: repo,
    sampleDetail: null,
    isLoading: repoQuery.isLoading,
    isError: repoQuery.isError,
    error: repoQuery.error,
    refetch: () => repoQuery.refetch(),
  };
}
