import { QueryClient } from '@tanstack/react-query'
import { ApiError } from './errors'

export interface AccountScope {
  userId: string
  merchantId?: string | null
  branchId?: string | null
}

export function accountQueryKey(scope: AccountScope) {
  return ['account', scope.userId, scope.merchantId ?? null, scope.branchId ?? null] as const
}

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: false,
        retry: (count, error) =>
          count === 0 &&
          error instanceof ApiError &&
          (error.kind === 'network' || error.kind === 'timeout' || error.info.status === 503) &&
          error.info.retryAt === undefined,
      },
      mutations: { retry: false },
    },
  })
}

export async function clearAccountQueries(client: QueryClient) {
  await client.cancelQueries()
  client.clear()
}
