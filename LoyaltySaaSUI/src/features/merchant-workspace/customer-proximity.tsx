import { useQueryClient } from '@tanstack/react-query'
import { LoaderCircle } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { useLoadingIndicator } from '@/hooks/use-loading-indicator'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { useSubmissionLock } from '@/lib/forms'
import { customerDetailKey, useOwnerApi, type Schema } from './api'

export function CustomerProximityControl({
  customerId,
  preference,
  canUpdate,
  refreshing,
  refresh,
}: {
  customerId: string
  preference: Schema['CustomerProximity']
  canUpdate: boolean
  refreshing: boolean
  refresh: () => void
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const title = useId()
  const hint = useId()
  const google = useId()
  const lock = useSubmissionLock()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<ApiError>()
  const { visible, extended } = useLoadingIndicator(saving)
  const key = customerDetailKey(api, customerId, undefined, true)

  const toggle = () =>
    lock(async () => {
      setSaving(true)
      setError(undefined)
      try {
        await cache.cancelQueries({ queryKey: key, exact: true })
        const proximity = await api.request<Schema['CustomerProximity']>(
          `/my/customers/${customerId}/proximity`,
          {
            method: 'PUT',
            data: { enabled: !preference.enabled } satisfies Schema['CustomerProximityUpdate'],
          },
        )
        cache.setQueryData<Schema['CustomerDetail']>(key, (current) =>
          current ? { ...current, proximity } : undefined,
        )
        toast.success(t('owner.customerProximity.saved'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') setError(issue)
      } finally {
        setSaving(false)
      }
    })

  return (
    <section
      aria-labelledby={title}
      className="grid min-w-0 gap-3 rounded-lg border border-border p-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold" id={title}>
          {t('owner.customerProximity.title')}
        </h2>
        <Button
          variant="outline"
          role="switch"
          aria-checked={preference.enabled}
          aria-labelledby={title}
          aria-describedby={`${hint} ${google}`}
          aria-busy={saving}
          disabled={!canUpdate || saving || refreshing}
          onClick={() => void toggle()}
          className="px-3"
        >
          <span
            aria-hidden="true"
            className={`flex h-5 w-9 items-center rounded-full border p-0.5 ${preference.enabled ? 'justify-end bg-primary' : 'justify-start border-border-strong bg-muted'}`}
          >
            <span
              className={`size-3.5 rounded-full ${preference.enabled ? 'bg-primary-foreground' : 'bg-foreground'}`}
            />
          </span>
          <span>{t(preference.enabled ? 'owner.enabled' : 'owner.disabled')}</span>
          {visible && (
            <LoaderCircle className="size-4 motion-safe:animate-spin" aria-hidden="true" />
          )}
        </Button>
      </div>
      <p className="text-sm text-muted-foreground" id={hint}>
        {t('owner.customerProximity.description')}
      </p>
      <p className="text-sm text-muted-foreground" id={google}>
        {t('owner.customerProximity.google')}
      </p>
      {!canUpdate && (
        <p className="text-sm text-muted-foreground">{t('owner.customerProximity.permission')}</p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground" role="status">
          {t(
            extended
              ? 'feedback.extended'
              : `owner.customerProximity.update.${preference.apple_update}`,
          )}
        </p>
        {(preference.apple_update === 'queued' || preference.apple_update === 'failed') && (
          <Button variant="ghost" disabled={refreshing || saving} onClick={refresh}>
            {t('owner.customerProximity.refresh')}
          </Button>
        )}
      </div>
      <FormFailure error={error} />
    </section>
  )
}
