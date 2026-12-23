import { QueryClientProvider } from '@tanstack/react-query'
import type { i18n as I18nInstance } from 'i18next'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { I18nextProvider } from 'react-i18next'
import { PreferencesProvider } from '@/features/preferences/provider'
import { i18n } from '@/i18n'
import {
  accountQueryKey,
  clearAccountQueries,
  makeQueryClient,
  type AccountScope,
} from '@/lib/api/query'

function SessionQueries({ children }: { children: ReactNode }) {
  const [client] = useState(makeQueryClient)
  const mounted = useRef(false)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      // React's development effect replay reattaches to the same provider.
      queueMicrotask(() => {
        if (!mounted.current) void clearAccountQueries(client)
      })
    }
  }, [client])
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

export function AppProviders({
  children,
  scope,
  locale = i18n,
}: {
  children: ReactNode
  scope?: AccountScope
  locale?: I18nInstance
}) {
  const scopeKey = scope ? JSON.stringify(accountQueryKey(scope)) : 'device'
  return (
    <I18nextProvider i18n={locale}>
      <PreferencesProvider accountId={scope?.userId}>
        <SessionQueries key={scopeKey}>{children}</SessionQueries>
      </PreferencesProvider>
    </I18nextProvider>
  )
}
