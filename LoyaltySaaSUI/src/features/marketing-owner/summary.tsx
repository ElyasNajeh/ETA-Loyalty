import { useTranslation } from 'react-i18next'
import { useOutletContext } from 'react-router'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { MessagePreview } from './preview'
import { useOwnerApi, type Schema } from '@/features/merchant-workspace/api'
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
        [t('marketingOwner.accepted'), count(data.google.accepted)],
        [t('marketingOwner.failed'), count(data.google.failed)],
        [t('marketingOwner.pending'), count(data.google.pending)],
        [t('marketingOwner.skipped'), count(data.google.skipped)],
      ]}
    />
  )
}

export function ProviderPolicy() {
  const { t } = useTranslation()
  const policy = useMarketingPolicy()
  const branding = useOutletContext<WorkspaceBranding>()
  return (
    <QuerySection query={policy}>
      {(data) => (
        <section className="workspace-panel grid gap-2 text-sm">
          <h2 className="font-semibold">{t('marketingOwner.capabilities')}</h2>
          <p>
            {t(
              data.google_delivery_blocker || !data.marketing_enabled
                ? 'marketingOwner.deliveryBlocked'
                : 'marketingOwner.googleDelivery',
            )}
          </p>
          <p>{t('marketingOwner.appleUpdate')}</p>
          <p>
            {t('marketingOwner.balanceSettings', {
              apple: t(data.apple_balance_notifications ? 'owner.enabled' : 'owner.disabled'),
              google: t(data.google_balance_notifications ? 'owner.enabled' : 'owner.disabled'),
            })}
          </p>
          {data.apple_balance_notifications && (
            <MessagePreview
              appleBalance
              merchant={branding.merchantName ?? t('workspace.merchant')}
              title=""
              message={t('marketingOwner.applePreviewMessage')}
            />
          )}
          <p className="text-muted-foreground">{t('marketingOwner.deviceLimitations')}</p>
        </section>
      )}
    </QuerySection>
  )
}
