import { Coins, UserRoundCheck, UserRoundPlus, Users } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { StatGrid } from '@/features/dashboard/sections'
import type { ReportPeriod } from '@/features/dashboard/period'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { formatInteger } from '@/lib/format'
import { useCustomerReport, useLoyaltyReport, useOwnerApi } from './api'

export function CustomerMetrics({ period }: { period: ReportPeriod }) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const customers = useCustomerReport(period)
  const loyalty = useLoyaltyReport(period)
  return (
    <div className="grid gap-3">
      <QuerySection query={customers}>
        {({ behavior, new_customers }) => (
          <StatGrid
            stats={[
              {
                label: t('owner.totalCustomers'),
                value: formatInteger(behavior.total_customers, language),
                icon: Users,
              },
              {
                label: t('owner.newCustomers'),
                value:
                  new_customers.current == null
                    ? '—'
                    : formatInteger(new_customers.current, language),
                icon: UserRoundPlus,
              },
              {
                label: t('owner.activeCustomers'),
                value: formatInteger(behavior.active, language),
                icon: UserRoundCheck,
              },
            ]}
          />
        )}
      </QuerySection>
      <QuerySection query={loyalty}>
        {({ outstanding_points, activity }) => (
          <StatGrid
            stats={[
              {
                label: t(
                  activity.program_type === 'STAMPS'
                    ? 'owner.outstandingStamps'
                    : 'owner.outstandingPoints',
                ),
                value: formatInteger(outstanding_points, language),
                icon: Coins,
              },
            ]}
          />
        )}
      </QuerySection>
      <p className="text-sm text-muted-foreground">{t('owner.customerMetricScope')}</p>
    </div>
  )
}
