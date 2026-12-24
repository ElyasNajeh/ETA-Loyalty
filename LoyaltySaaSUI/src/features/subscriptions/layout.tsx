import { useLayoutEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, Outlet, useMatches, useParams } from 'react-router'
import { Component as ManagementLayout } from '@/features/merchants/management-layout'
import ar from './ar.json'
import en from './en.json'
import { branchBillingPath, merchantBillingPath } from './api'

export function Component() {
  const { i18n } = useTranslation()
  const ready = useSyncExternalStore(
    (notify) => {
      i18n.store.on('added', notify)
      return () => i18n.store.off('added', notify)
    },
    () => Boolean(i18n.getResource('en', 'translation', 'billing.priceTitle')),
  )
  useLayoutEffect(() => {
    if (!ready) {
      i18n.addResourceBundle('ar', 'translation', { billing: ar }, true)
      i18n.addResourceBundle('en', 'translation', { billing: en }, true)
    }
  }, [i18n, ready])
  return ready ? <ManagementLayout /> : null
}

export function MerchantSubscriptionTabs() {
  const { t } = useTranslation()
  const { merchantId = '' } = useParams()
  const branch = useMatches().at(-1)?.params.branchId
  const path = branch ? branchBillingPath(merchantId, branch) : merchantBillingPath(merchantId)
  return (
    <div className="grid gap-4">
      <nav
        aria-label={t('billing.subscriptionSections')}
        className="flex flex-wrap gap-2 border-b border-border pb-2"
      >
        {(
          [
            ['', 'billing.coverage'],
            ['/history', 'billing.history'],
            ['/payments', 'workspace.payments'],
          ] as const
        ).map(([suffix, key]) => (
          <NavLink
            end={!suffix}
            key={key}
            to={`${path}${suffix}`}
            className="inline-flex min-h-11 items-center rounded-lg px-3 text-sm font-semibold text-muted-foreground hover:bg-muted aria-[current=page]:bg-muted aria-[current=page]:text-foreground"
          >
            {t(key)}
          </NavLink>
        ))}
      </nav>
      <Outlet />
    </div>
  )
}
