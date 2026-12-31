import { VoucherValue } from '@/components/shared/voucher-value'
import { useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { CardCode } from '@/features/customer-wallet/card-code'
import { Link, useOutletContext } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { EntityPicker } from '@/components/shared/entity-picker'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import { FormFailure } from '@/features/auth/form-controls'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { businessText, formatInteger } from '@/lib/format'
import { useSubmissionLock } from '@/lib/forms'
import {
  branchName,
  branchOperational,
  useBranchSubscription,
  useCustomerDetail,
  useOwnerApi,
  useOwnerBranch,
  type Schema,
} from './api'
import { BranchChoices } from './branch-selector'
import { ContextActions } from './operation-actions'
import { staffCan } from './staff-access'

const Lookup = lazy(() => import('./operations').then(({ Lookup }) => ({ default: Lookup })))
type Customer = Schema['CustomerIdentity']

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  const api = useOwnerApi()
  const branding = useOutletContext<WorkspaceBranding>()
  const query = useBranchSubscription(branch.branchId)
  const operational = Boolean(
    branch.branchId && (api.employee || (query.data && branchOperational(query.data))),
  )
  return (
    <section className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.quickService')}</h1>
      {api.employee ? (
        <p>
          <bdi>{branding.branchName}</bdi>
        </p>
      ) : (
        <details className="account-card">
          <summary className="cursor-pointer">
            {query.data ? branchName(query.data, api.language) : t('owner.chooseBranchForActions')}
          </summary>
          <BranchChoices value={branch.selected} onChange={branch.select} operational />
        </details>
      )}
      {operational && branch.branchId ? (
        <Service key={branch.branchId} branchId={branch.branchId} />
      ) : query.isFetching ? (
        <AsyncContent state="loading" />
      ) : api.employee || branch.selected || branch.invalid ? (
        <p role="status">
          {t(
            branch.selected || branch.invalid
              ? 'owner.branchOperationsUnavailable'
              : 'owner.chooseBranchForActions',
          )}
        </p>
      ) : null}
      <FormFailure error={query.error ?? undefined} />
    </section>
  )
}

function Service({ branchId }: { branchId: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const identity = useIdentity()
  const earn = staffCan(identity, 'earn')
  const redeem = staffCan(identity, 'redeem')
  const canView = staffCan(identity, 'customers')
  const [customer, setCustomer] = useState<Customer>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  const detail = useCustomerDetail(
    canView && (!redeem || !customer?.loyalty_code) ? customer?.id : undefined,
    branchId,
  )
  const code = customer?.loyalty_code
  const lookup = useQuery<Customer, ApiError>({
    queryKey: [...api.key, 'customers', 'service-balance', branchId, customer?.id],
    enabled: !redeem && !canView && earn && Boolean(code),
    initialData: customer,
    queryFn: ({ signal }) =>
      api.request('/my/loyalty/customer-lookup', {
        method: 'POST',
        data: { loyalty_code: code },
        signal,
      }),
  })
  const points =
    detail.data?.points_balance ?? lookup.data?.points_balance ?? customer?.points_balance
  const voucher = detail.data
    ? detail.data.voucher_balance
    : lookup.data
      ? lookup.data.voucher_balance
      : customer?.voucher_balance
  const heading = useRef<HTMLHeadingElement>(null)
  const { link } = useOwnerBranch()
  function select(next?: Customer) {
    setCustomer(next)
    setError(undefined)
    heading.current?.focus()
  }
  return (
    <div className="account-card grid min-w-0 gap-4">
      <h2 ref={heading} tabIndex={-1} className="text-lg font-semibold">
        {customer ? <bdi>{customer.full_name}</bdi> : t('owner.findCustomer')}
      </h2>
      {customer ? (
        <>
          <CardCode
            code={
              customer.loyalty_code ?? (detail.isSuccess ? detail.data.loyalty_code : undefined)
            }
          />
          {!redeem && (
            <>
              {points != null && (
                <p>
                  {t(
                    api.programType === 'STAMPS' ? 'owner.totalStampBalance' : 'owner.totalBalance',
                  )}{' '}
                  <bdi>{formatInteger(points, api.language)}</bdi>
                </p>
              )}
              <VoucherValue value={voucher} language={api.language} />
            </>
          )}
          {redeem && <Balance key={customer.id} customer={customer} branchId={branchId} />}
          <ContextActions actions={redeem ? ['earn'] : ['earn', 'redeem']} customer={customer} />
          <div className="flex flex-wrap gap-2">
            {canView && (
              <Button asChild variant="outline">
                <Link
                  to={link(`/${api.employee ? 'employee' : 'merchant'}/customers/${customer.id}`)}
                >
                  {t('owner.customerDetails')}
                </Link>
              </Button>
            )}
            <Button variant="outline" onClick={() => select()}>
              {t('owner.nextCustomer')}
            </Button>
          </div>
        </>
      ) : (
        <>
          {(earn || redeem) && (
            <Suspense fallback={<AsyncContent state="loading" />}>
              <Lookup
                request={api.request}
                redeemOnly={!earn}
                pending={pending}
                onCustomer={select}
                run={(task) =>
                  lock(async () => {
                    setPending(true)
                    setError(undefined)
                    try {
                      await task()
                    } catch (failure) {
                      const issue = normalizeApiError(failure)
                      if (issue.kind !== 'cancelled') setError(issue)
                    } finally {
                      setPending(false)
                    }
                  })
                }
              />
            </Suspense>
          )}
          <FormFailure error={error} />
          {canView && (
            <EntityPicker<Schema['CustomerListRow']>
              title={t('owner.customerSearch')}
              scope={[...api.key, 'customers', 'service', branchId]}
              load={(params, signal) =>
                api.request('/my/customers', { params: { ...params, is_active: true }, signal })
              }
              display={(row) => row.full_name}
              selected={[]}
              pick={select}
            />
          )}
          {redeem && !canView && (
            <EntityPicker<Customer>
              title={t('owner.customerSearch')}
              scope={[...api.key, 'customers', 'redemption-search', branchId]}
              minimumSearchLength={2}
              load={(params, signal) =>
                api.request('/my/rewards/customer-lookup', { method: 'POST', data: params, signal })
              }
              display={(row) => row.full_name}
              selected={[]}
              pick={select}
            />
          )}
          <ContextActions actions={['register', 'qr']} />
        </>
      )}
    </div>
  )
}

function Balance({ customer, branchId }: { customer: Customer; branchId: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const query = useQuery<Schema['RedemptionPreview'], ApiError>({
    queryKey: [...api.key, 'reward-preview', 'service', branchId, customer.id],
    queryFn: ({ signal }) =>
      api.request('/my/rewards/redemptions/preview', {
        method: 'POST',
        signal,
        data: { customer_id: customer.id, branch_id: branchId, page_size: 10 },
      }),
  })
  return (
    <QuerySection query={query}>
      {(data) => {
        const eligible = data.rewards.items.filter((item) => item.eligible)
        return (
          <div className="grid gap-2">
            <p>
              {t(data.program_type === 'STAMPS' ? 'owner.totalStampBalance' : 'owner.totalBalance')}{' '}
              <bdi>{formatInteger(data.points_balance, api.language)}</bdi>
            </p>
            <p>
              {t(
                data.program_type === 'STAMPS'
                  ? 'owner.redeemableStampBalance'
                  : 'owner.redeemableBalance',
              )}{' '}
              <bdi>{formatInteger(data.redeemable_balance, api.language)}</bdi>
            </p>
            <VoucherValue
              value={
                data.rewards.items.flatMap((reward) =>
                  reward.maximum_voucher_amount != null && reward.currency
                    ? [{ amount: reward.maximum_voucher_amount, currency: reward.currency }]
                    : [],
                )[0]
              }
              language={api.language}
            />
            {eligible.length > 0 && (
              <ul>
                {eligible.map((item) => (
                  <li key={item.id} className="break-words">
                    <bdi>
                      {
                        businessText(
                          { ar: item.name_ar, en: item.name_en, legacy: item.name },
                          api.language,
                        )?.text
                      }
                    </bdi>
                  </li>
                ))}
              </ul>
            )}
            <ContextActions
              actions={['redeem']}
              customer={customer}
              programType={data.program_type}
            />
          </div>
        )
      }}
    </QuerySection>
  )
}
