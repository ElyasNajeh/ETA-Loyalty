import { useCallback, useLayoutEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { Outlet, useOutletContext } from 'react-router'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import ar from './ar.json'
import en from './en.json'
import './management.css'

export function Component() {
  const branding = useOutletContext<WorkspaceBranding>()
  const { i18n } = useTranslation()
  const subscribe = useCallback(
    (notify: () => void) => {
      i18n.store.on('added', notify)
      return () => {
        i18n.store.off('added', notify)
      }
    },
    [i18n],
  )
  const resourcesReady = () =>
    Boolean(i18n.getResource('en', 'translation', 'manage.merchantDetails'))
  const ready = useSyncExternalStore(subscribe, resourcesReady)
  useLayoutEffect(() => {
    if (!ready) {
      i18n.addResourceBundle('ar', 'translation', { manage: ar }, true)
      i18n.addResourceBundle('en', 'translation', { manage: en }, true)
    }
  }, [i18n, ready])
  return ready ? <Outlet context={branding} /> : null
}
