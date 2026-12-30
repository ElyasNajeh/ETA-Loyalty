import { useTranslation } from 'react-i18next'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useOwnerApi, type Schema } from '@/features/merchant-workspace/api'
import { LoadingButton } from '@/components/shared/loading-button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { FormFailure } from '@/features/auth/form-controls'
import { normalizeApiError } from '@/lib/api/errors'
import { hasCoverage, useOwnerEntitlement } from '@/features/merchant-workspace/api'
import { Metrics, QuerySection } from '@/features/subscriptions/list-ui'
import { formatInteger } from '@/lib/format'
import { useMarketingPolicy } from './api'

export function MarketingMetrics({ data }: { data: Schema['MarketingOverview'] }) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const count = (value: number) => formatInteger(value, language)
  return (
    <Metrics
      values={[
        [t('marketingOwner.campaignCount'), count(data.total_campaigns)],
        [t('marketingOwner.uniqueRecipients'), count(data.distinct_targeted_customers)],
        [t('marketingOwner.accepted'), count(data.google.accepted + data.apple.accepted)],
        [t('marketingOwner.failed'), count(data.google.failed + data.apple.failed)],
        [t('marketingOwner.pending'), count(data.google.pending + data.apple.pending)],
        [t('marketingOwner.skipped'), count(data.google.skipped + data.apple.skipped)],
      ]}
    />
  )
}

export function ProviderPolicy() {
  const { t } = useTranslation()
  const policy = useMarketingPolicy()
  return (
    <QuerySection query={policy}>
      {(data) =>
        !data.marketing_enabled || (data.apple_delivery_blocker && data.google_delivery_blocker) ? (
          <p role="status" className="text-sm text-muted-foreground">
            {t(
              data.marketing_enabled
                ? 'marketingOwner.deliveryBlocked'
                : 'marketingOwner.marketingDisabled',
            )}
          </p>
        ) : null
      }
    </QuerySection>
  )
}

export function NotificationSettings() {
  const { t } = useTranslation()
  const policy = useMarketingPolicy()
  return (
    <details className="workspace-panel">
      <summary className="cursor-pointer font-semibold">
        {t('marketingOwner.notificationSettings')}
      </summary>
      <QuerySection query={policy}>
        {(data) => (
          <>
            <div className="grid gap-1 py-3 text-sm">
              <p className="font-semibold">{t('marketingOwner.balanceRequests')}</p>
              {(['APPLE', 'GOOGLE'] as const).map((provider) => {
                const enabled =
                  provider === 'APPLE'
                    ? data.apple_balance_notifications
                    : data.google_balance_notifications
                return (
                  <p key={provider}>
                    {t(`marketingOwner.provider.${provider}`)} ·{' '}
                    {t(enabled ? 'owner.enabled' : 'owner.disabled')}
                  </p>
                )
              })}
              <p className="text-muted-foreground">{t('marketingOwner.balanceLimits')}</p>
            </div>
            <RewardAlerts enabled={data.reward_alerts_enabled ?? false} />
          </>
        )}
      </QuerySection>
    </details>
  )
}

function RewardAlerts({ enabled }: { enabled: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const entitlement = useOwnerEntitlement()
  const cache = useQueryClient()
  const [draft, setDraft] = useState<boolean>()
  const editable = hasCoverage(entitlement.data?.status)
  const save = useMutation({
    mutationFn: (next: boolean) =>
      api.request('/my/marketing/reward-alerts', { method: 'PUT', data: { enabled: next } }),
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: [...api.key, 'marketing', 'policy'] })
      setDraft(undefined)
    },
  })
  const dirty = draft !== undefined && draft !== enabled
  return (
    <div className="grid gap-2 border-t border-border pt-3">
      <UnsavedChanges dirty={dirty} pending={save.isPending} watchSearch />
      <label className="flex min-h-11 items-center gap-2">
        <input
          type="checkbox"
          checked={draft ?? enabled}
          disabled={!editable || save.isPending}
          onChange={(event) => setDraft(event.currentTarget.checked)}
        />
        {t('marketingOwner.rewardAlerts')}
      </label>
      <p>{t('marketingOwner.rewardAlertsHelp')}</p>
      <FormFailure error={save.error ? normalizeApiError(save.error) : undefined} />
      <LoadingButton
        className="justify-self-start"
        pending={save.isPending}
        disabled={!editable || !dirty}
        onClick={() => {
          if (draft !== undefined && !save.isPending) save.mutate(draft)
        }}
      >
        {t('actions.save')}
      </LoadingButton>
    </div>
  )
}
