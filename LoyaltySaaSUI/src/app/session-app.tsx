import { useSyncExternalStore, type ComponentProps } from 'react'
import { RouterProvider } from 'react-router/dom'
import { useAuth } from '@/features/auth/context'
import { AppProviders } from './providers'

export function SessionApp({ router }: ComponentProps<typeof RouterProvider>) {
  const session = useAuth()
  // Wallet enrollment and recovery keep device preferences while the admin session restores.
  const publicWallet = useSyncExternalStore(router.subscribe, () =>
    router.state.matches.some(({ route }) => route.handle === 'publicWallet'),
  )
  const identity =
    !publicWallet && session.status === 'authenticated' ? session.identity : undefined
  return (
    <AppProviders
      scope={
        identity
          ? { userId: identity.id, merchantId: identity.merchant_id, branchId: identity.branch_id }
          : undefined
      }
    >
      <RouterProvider router={router} />
    </AppProviders>
  )
}
