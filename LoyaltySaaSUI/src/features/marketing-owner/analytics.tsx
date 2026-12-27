import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import type { ReportPeriod } from '@/features/dashboard/period'
import { Panel } from '@/features/dashboard/sections'
import { useOwnerApi, type Schema } from '@/features/merchant-workspace/api'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { businessText, formatInteger } from '@/lib/format'
import { useMarketingReport } from './api'
import { MarketingMetrics } from './summary'

const Trend = lazy(() => import('@/features/dashboard/charts'))

export default function MarketingAnalytics({
  period,
  branchId,
}: {
  period: ReportPeriod
  branchId?: string
}) {
  const { t } = useTranslation()
  const report = useMarketingReport(branchId, period, true)
  return (
    <QuerySection query={report}>
      {(data) => (
        <>
          <MarketingMetrics data={data} />
          <p className="text-sm text-muted-foreground">{t('marketingOwner.analyticsScope')}</p>
          <Panel title={t('marketingOwner.trends')}>
            <Suspense fallback={<AsyncContent state="loading" />}>
              <Trend series={data.activity ?? []} />
            </Suspense>
          </Panel>
          <Panel title={t('marketingOwner.campaignComparison')}>
            <Ranking rows={data.campaigns ?? []} />
          </Panel>
          <Panel title={t('marketingOwner.branchComparison')}>
            <Ranking rows={data.branches ?? []} />
          </Panel>
        </>
      )}
    </QuerySection>
  )
}

function Ranking({ rows }: { rows: Schema['MarketingGroup'][] }) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  return rows.length ? (
    <ul className="divide-y divide-border">
      {rows.map((row) => (
        <li key={row.id} className="flex flex-wrap justify-between gap-2 py-2">
          <bdi>
            {businessText({ ar: row.name_ar, en: row.name_en, legacy: row.name }, language)?.text}
          </bdi>
          <span>
            {t('marketingOwner.comparisonValue', {
              targeted: formatInteger(row.recipients, language),
              accepted: formatInteger(row.accepted, language),
              failed: formatInteger(row.failed, language),
            })}
          </span>
        </li>
      ))}
    </ul>
  ) : (
    <p>{t('billing.noRecords')}</p>
  )
}
