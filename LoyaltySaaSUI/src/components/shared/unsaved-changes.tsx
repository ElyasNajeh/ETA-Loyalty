import { useTranslation } from 'react-i18next'
import { useBeforeUnload, useBlocker } from 'react-router'
import { ConfirmDialog } from '@/components/ui/alert-dialog'

export function UnsavedChanges({
  dirty,
  pending = false,
  watchSearch = false,
}: {
  dirty: boolean
  pending?: boolean
  watchSearch?: boolean
}) {
  const { t } = useTranslation()
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      dirty &&
      (currentLocation.pathname !== nextLocation.pathname ||
        (watchSearch && currentLocation.search !== nextLocation.search)),
  )
  useBeforeUnload((event) => {
    if (dirty) event.preventDefault()
  })
  return (
    <ConfirmDialog
      open={blocker.state === 'blocked'}
      onCancel={() => blocker.reset?.()}
      title={t(pending ? 'manage.saving' : 'auth.discardTitle')}
      description={t(pending ? 'manage.waitForSave' : 'auth.discardDescription')}
      confirmLabel={t(pending ? 'actions.cancel' : 'auth.discard')}
      onConfirm={() => (pending ? blocker.reset?.() : blocker.proceed?.())}
    />
  )
}
