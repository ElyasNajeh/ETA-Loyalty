import type { ComponentProps } from 'react'
import { RouterProvider } from 'react-router/dom'
import { useAuth } from '@/features/auth/context'
import { AppProviders } from './providers'

export function SessionApp({ router }: ComponentProps<typeof RouterProvider>) {
  const session = useAuth()
  const identity = session.status === 'authenticated' ? session.identity : undefined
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
