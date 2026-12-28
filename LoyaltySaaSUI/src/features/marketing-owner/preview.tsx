import { Bell } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { Schema } from '@/features/merchant-workspace/api'
import { formatInteger } from '@/lib/format'

export function MessagePreview({
  merchant,
  title,
  message,
  appleBalance = false,
  delivery = 'GOOGLE',
}: {
  merchant: string
  title: string
  message: string
  appleBalance?: boolean
  delivery?: Schema['DeliveryProvider']
}) {
  const { t } = useTranslation()
  const apple = !appleBalance && delivery !== 'GOOGLE'
  return (
    <figure className="grid min-w-0 gap-3 rounded-xl border border-border bg-muted/40 p-4">
      <figcaption className="text-sm font-semibold">
        {t(
          appleBalance
            ? 'marketingOwner.applePreview'
            : apple
              ? 'marketingOwner.offerPreview'
              : 'marketingOwner.preview',
        )}
      </figcaption>
      <div className="grid min-w-0 gap-2 rounded-lg border border-border bg-surface p-3">
        <p className="flex items-center gap-2 text-sm font-semibold">
          <Bell className="size-4 shrink-0" aria-hidden="true" />
          <bdi>{merchant}</bdi>
        </p>
        {title && (
          <strong dir="auto" className="wrap-anywhere">
            {title}
          </strong>
        )}
        {message && (
          <p dir="auto" className="text-sm whitespace-pre-wrap wrap-anywhere">
            {message}
          </p>
        )}
      </div>
      {apple && (
        <p className="text-sm text-muted-foreground">{t('marketingOwner.appleOfferNote')}</p>
      )}
      {delivery === 'BOTH' && (
        <p className="text-sm text-muted-foreground">{t('marketingOwner.googleOfferNote')}</p>
      )}
      <p className="text-sm text-muted-foreground">{t('marketingOwner.previewNote')}</p>
    </figure>
  )
}

export function AudienceCounts({
  data,
  language,
}: {
  data: Schema['AudiencePreview']
  language: 'ar' | 'en'
}) {
  const { t } = useTranslation()
  return (
    <dl className="grid gap-2 text-sm sm:grid-cols-2">
      {(
        [
          ['targeted', data.targeted_customers],
          ['eligible', data.google_marketing_eligible_customers],
          ['googleSaved', data.google_reported_saved_customers],
          ['appleRegistered', data.apple_registered_customers],
          ['eligibleApple', data.apple_marketing_eligible_customers ?? 0],
        ] as const
      ).map(([key, value]) => (
        <div key={key} className="account-card min-w-0">
          <dt>{t(`marketingOwner.${key}`)}</dt>
          <dd className="font-bold">
            <bdi>{formatInteger(value, language)}</bdi>
          </dd>
        </div>
      ))}
    </dl>
  )
}
