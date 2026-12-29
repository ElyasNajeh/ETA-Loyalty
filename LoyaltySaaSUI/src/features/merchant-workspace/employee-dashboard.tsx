import { useQuery } from '@tanstack/react-query'
import { ScanLine } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useOutletContext } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { ApiError } from '@/lib/api/errors'
import { formatDate, formatInteger } from '@/lib/format'
import { useOwnerApi, type Schema } from './api'
import { ContextActions } from './operation-actions'
import { staffCan } from './staff-access'
import { transactionLabel } from './loyalty-input'

const metrics = ['registrations', 'transactions', 'earned_points', 'redemptions'] as const

export function Component() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const api = useOwnerApi()
  const { merchantName, branchName, pending, error, retry } = useOutletContext<WorkspaceBranding>()
  const canScan = staffCan(identity, 'earn') || staffCan(identity, 'redeem')
  const report = useQuery<Schema['EmployeeOverview'], ApiError>({
    queryKey: [...api.key, 'dashboard', 'today'],
    queryFn: ({ signal }) =>
      api.request('/analytics/employee/overview', {
        params: { preset: 'TODAY', limit: 5 },
        signal,
      }),
  })
  return (
    <div className="grid min-w-0 gap-4">
      <header>
        <h1 className="text-2xl font-bold">
          <bdi>{identity.full_name}</bdi>
        </h1>
        <p className="flex flex-wrap gap-x-3 text-muted-foreground">
          {merchantName && <bdi>{merchantName}</bdi>}
          {branchName && <bdi>{branchName}</bdi>}
        </p>
      </header>
      {pending && <AsyncContent state="loading" />}
      {error && (
        <AsyncContent
          state="error"
          title={t('workspace.brandingUnavailable')}
          description={t('feedback.errorDescription')}
          error={error instanceof ApiError ? error : undefined}
          retry={retry}
        />
      )}
      <section className="account-card grid gap-3">
        <h2 className="text-lg font-semibold">{t('workspace.quickService')}</h2>
        <div className="flex flex-wrap gap-2">
          {canScan && (
            <Button asChild>
              <Link to="/employee/service">
                <ScanLine className="size-4" aria-hidden="true" />
                {t('owner.action.scan')}
              </Link>
            </Button>
          )}
          {staffCan(identity, 'customers') && (
            <Button asChild variant="outline">
              <Link to="/employee/customers">{t('owner.findCustomer')}</Link>
            </Button>
          )}
        </div>
        <ContextActions
          actions={['register', 'qr', 'earn', 'redeem']}
          programType={report.data?.program_type}
        />
      </section>
      <section className="account-card grid gap-3">
        <h2 className="text-lg font-semibold">{t('owner.dailyActivity')}</h2>
        <QuerySection query={report}>
          {(data) => {
            const items = metrics.flatMap((key) =>
              data[key] == null ? [] : [[key, data[key]] as const],
            )
            return (
              <>
                {items.length > 0 && (
                  <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {items.map(([key, value]) => (
                      <div key={key}>
                        <dt className="text-muted-foreground">
                          {t(
                            key === 'earned_points' && data.program_type === 'STAMPS'
                              ? 'owner.earnedStamps'
                              : `owner.employeeMetric.${key}`,
                          )}
                        </dt>
                        <dd className="text-xl font-semibold">
                          <bdi>{formatInteger(value, api.language)}</bdi>
                        </dd>
                      </div>
                    ))}
                  </dl>
                )}
                {data.recent.length ? (
                  <ul className="divide-y divide-border">
                    {data.recent.map((item) => (
                      <li key={item.id} className="flex flex-wrap justify-between gap-2 py-2">
                        <span>
                          {t(transactionLabel(item.kind, item.program_type), {
                            defaultValue: t('owner.activity'),
                          })}
                        </span>
                        {item.points_delta != null && (
                          <bdi>{formatInteger(item.points_delta, api.language)}</bdi>
                        )}
                        <bdi>{formatDate(item.at, api.language, true)}</bdi>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>{t('billing.noRecords')}</p>
                )}
              </>
            )
          }}
        </QuerySection>
      </section>
    </div>
  )
}
