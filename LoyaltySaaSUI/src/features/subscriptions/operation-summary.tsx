import { useTranslation } from 'react-i18next'
import { usePreferences } from '@/features/preferences/context'
import type { CheckoutQuote, Period, TrialPreview } from './api'
import { adjustment, date, money } from './format'

export function OperationSummary({
  quote,
  period,
}: {
  quote: CheckoutQuote | TrialPreview
  period?: Period
}) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const paid = 'quote' in quote ? quote : undefined
  const trial = 'cost' in quote ? quote : undefined
  const change = adjustment(paid?.original_price, paid?.final_price)
  const rows = [
    [t('billing.starts'), date(quote.starts_at, language, true)],
    [t('billing.expires'), date(quote.expires_at, language, true)],
    [t('billing.branches'), t('billing.branchCount', { count: quote.branch_count })],
    ...(period
      ? [[t('billing.currentPeriod'), t('billing.branchCount', { count: period.branch_count })]]
      : []),
    ...(paid?.remaining_days != null
      ? [[t('billing.expires'), t('billing.remaining', { count: paid.remaining_days })]]
      : []),
    ...(paid && paid.original_price != null
      ? [[t('billing.originalPrice'), money(paid.original_price, language)]]
      : []),
    ...(change
      ? [
          [
            t(change.decrease ? 'billing.discount' : 'billing.adjustment'),
            money(change.amount, language),
          ],
        ]
      : []),
    ...(trial?.current_expiration
      ? [[t('billing.currentExpiration'), date(trial.current_expiration, language, true)]]
      : []),
    [t('billing.finalPrice'), money(paid?.final_price ?? trial?.cost, language)],
  ]
  return (
    <div className="grid gap-3 rounded-lg border border-border bg-muted/40 p-3">
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs font-semibold text-muted-foreground">{label}</dt>
            <dd>
              <bdi>{value}</bdi>
            </dd>
          </div>
        ))}
      </dl>
      {paid?.custom_pricing_required && paid.final_price == null && (
        <p role="status" className="text-sm">
          {t('billing.customRequired')}
        </p>
      )}
      {paid?.future_upgrade && <p className="text-sm">{t('billing.fullFuturePrice')}</p>}
      {paid?.other_prepaid_periods?.length || paid?.more_prepaid_periods ? (
        <div className="grid gap-1 text-sm">
          <p>{t('billing.futureSeparate')}</p>
          {paid.other_prepaid_periods?.map((item) => (
            <p key={item.subscription_id}>
              <bdi>
                {date(item.starts_at, language)} – {date(item.expires_at, language)}
              </bdi>{' '}
              · {t(item.branch_covered ? 'billing.covered' : 'billing.uncovered')}
            </p>
          ))}
          {paid.more_prepaid_periods && <p>{t('billing.moreFuture')}</p>}
        </div>
      ) : null}
    </div>
  )
}
