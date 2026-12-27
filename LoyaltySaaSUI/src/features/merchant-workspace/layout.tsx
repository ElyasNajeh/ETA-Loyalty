import { useLayoutEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet, useOutletContext } from 'react-router'
import arDashboard from '@/features/dashboard/ar.json'
import enDashboard from '@/features/dashboard/en.json'
import arMarketing from '@/features/marketing-owner/ar.json'
import enMarketing from '@/features/marketing-owner/en.json'
import arManage from '@/features/merchants/ar.json'
import enManage from '@/features/merchants/en.json'
import arBilling from '@/features/subscriptions/ar.json'
import enBilling from '@/features/subscriptions/en.json'
import '@/features/merchants/management.css'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import ar from './ar.json'
import en from './en.json'

export function Component() {
  const { i18n } = useTranslation()
  const branding = useOutletContext<WorkspaceBranding>()
  const ready = useSyncExternalStore(
    (notify) => {
      i18n.store.on('added', notify)
      return () => i18n.store.off('added', notify)
    },
    () => Boolean(i18n.getResource('en', 'translation', 'owner.profile')),
  )
  useLayoutEffect(() => {
    if (ready) return
    i18n.addResourceBundle(
      'ar',
      'translation',
      {
        dashboard: arDashboard,
        manage: arManage,
        billing: arBilling,
        owner: ar,
        marketingOwner: arMarketing,
      },
      true,
    )
    i18n.addResourceBundle(
      'en',
      'translation',
      {
        dashboard: enDashboard,
        manage: enManage,
        billing: enBilling,
        owner: en,
        marketingOwner: enMarketing,
      },
      true,
    )
  }, [i18n, ready])
  return ready ? <Outlet context={branding} /> : null
}
