import { VoucherValue } from '@/components/shared/voucher-value'
import { useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useParams } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { CardCode } from '@/features/customer-wallet/card-code'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import { staffCan } from './staff-access'
import { validEntityId } from '@/features/auth/contracts'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { ApiError } from '@/lib/api/errors'
import { businessText, formatDate, formatInteger } from '@/lib/format'
import { useCustomerDetail, useOwnerApi, useOwnerBranch, type Schema } from './api'
import { CustomerProximityControl } from './customer-proximity'
import { ContextActions } from './operation-actions'
import { InvalidBranch } from './presentation'
import { WorkspaceTabs } from './workspace-tabs'

const EditCustomerPhone = lazy(() => import('./edit-customer-phone'))
const RecoveryDialog = lazy(() => import('./recovery-dialog'))
const TransactionHistory = lazy(() =>
  import('./transactions').then(({ TransactionHistory }) => ({ default: TransactionHistory })),
)
const tabs = ['overview', 'balances', 'transactions', 'card'] as const
type Customer = Schema['CustomerDetail']

export function Component() {
  const { customerId } = useParams()
  const branch = useOwnerBranch()
  const { t } = useTranslation()
  if (branch.invalid) return <InvalidBranch />
  if (!validEntityId(customerId))
    return (
      <AsyncContent
        state="error"
        title={t('feedback.notFoundTitle')}
        description={t('feedback.notFoundDescription')}
      />
    )
  return <CustomerDetails key={`${customerId}/${branch.branchId ?? ''}`} customerId={customerId} />
}

function CustomerDetails({ customerId }: { customerId: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const identity = useIdentity()
  const canUpdate = staffCan(identity, 'updateCustomer')
  const canRecover = staffCan(identity, 'recover')
  const canReadHistory = staffCan(identity, 'transactions')
  const location = useLocation()
  const listState: { listSearch?: unknown } | null = location.state
  const returnParams = new URLSearchParams(
    typeof listState?.listSearch === 'string' ? listState.listSearch : '',
  )
  if (returnParams.get('branch') !== (branch.branchId ?? null)) returnParams.delete('page')
  if (branch.branchId) returnParams.set('branch', branch.branchId)
  else returnParams.delete('branch')
  const detail = useCustomerDetail(customerId, undefined, true)
  const [recovery, setRecovery] = useState(false)
  const [editingPhone, setEditingPhone] = useState(false)
  return (
    <div className="grid min-w-0 gap-4">
      <Link
        className="justify-self-start text-link underline"
        to={{
          pathname: api.employee ? '/employee/customers' : '/merchant/customers',
          search: returnParams.toString(),
        }}
      >
        {t('owner.backToCustomers')}
      </Link>
      <QuerySection query={detail}>
        {(data) => (
          <>
            <h1 className="text-2xl font-bold">
              <bdi>{data.full_name}</bdi>
            </h1>
            <WorkspaceTabs
              items={tabs.filter((tab) =>
                tab === 'transactions'
                  ? canReadHistory
                  : tab === 'balances'
                    ? data.loyalty != null
                    : true,
              )}
              initial="overview"
              label="owner.viewCustomer"
              tabLabel={(tab) =>
                t(
                  tab === 'balances' && api.programType === 'STAMPS'
                    ? 'owner.stampBalancesTab'
                    : `owner.customerTab.${tab}`,
                )
              }
            >
              {(tab) =>
                tab === 'transactions' ? (
                  <Suspense fallback={<AsyncContent state="loading" />}>
                    <TransactionHistory customerId={customerId} />
                  </Suspense>
                ) : (
                  <section className="workspace-panel grid min-w-0 gap-4">
                    {tab === 'overview' && (
                      <>
                        <dl className="grid gap-4 sm:grid-cols-2">
                          <Detail label={t('manage.phone')} value={data.phone} />
                          <Detail
                            label={t('monitor.birthDateDetails')}
                            value={
                              data.date_of_birth
                                ? formatDate(data.date_of_birth, api.language)
                                : t('monitor.birthDateMissing')
                            }
                          />
                          <Detail
                            label={t('owner.registrationBranch')}
                            value={detailBranch(data, data.registration_branch_id, api.language)}
                          />
                          <Detail
                            label={t('owner.registeredAt')}
                            value={formatDate(data.created_at, api.language, true)}
                          />
                          <Detail
                            label={t('owner.customerStatus')}
                            value={t(data.is_active ? 'owner.enabled' : 'owner.disabled')}
                          />
                          {data.points_balance != null && !data.loyalty && (
                            <Detail
                              label={t(
                                api.programType === 'STAMPS'
                                  ? 'owner.totalStampBalance'
                                  : 'owner.totalBalance',
                              )}
                              value={formatInteger(data.points_balance, api.language)}
                            />
                          )}
                          {data.loyalty && (
                            <>
                              <Detail
                                label={t(
                                  api.programType === 'STAMPS'
                                    ? 'owner.totalStampBalance'
                                    : 'owner.totalBalance',
                                )}
                                value={formatInteger(data.loyalty.points_balance, api.language)}
                              />
                              <Detail
                                label={t('owner.visits')}
                                value={formatInteger(data.loyalty.total_visits, api.language)}
                              />
                            </>
                          )}
                        </dl>
                        {canUpdate &&
                          (editingPhone ? (
                            <Suspense fallback={<AsyncContent state="loading" />}>
                              <EditCustomerPhone
                                customer={data}
                                close={() => setEditingPhone(false)}
                              />
                            </Suspense>
                          ) : (
                            <Button
                              className="justify-self-start"
                              variant="outline"
                              onClick={() => setEditingPhone(true)}
                            >
                              {t('owner.editCustomerPhone')}
                            </Button>
                          ))}
                        {data.proximity && (
                          <CustomerProximityControl
                            customerId={data.id}
                            preference={data.proximity}
                            canUpdate={canUpdate}
                            refreshing={detail.isFetching}
                            refresh={() => void detail.refetch()}
                          />
                        )}
                        <VoucherValue value={data.voucher_balance} language={api.language} />
                        {data.is_active && (
                          <ContextActions actions={['earn', 'redeem']} customer={data} />
                        )}
                        {data.is_active && !api.employee && (
                          <Button asChild variant="outline">
                            <Link
                              to={{
                                pathname: '/merchant/marketing/new',
                                search: new URLSearchParams({
                                  customer: data.id,
                                  ...(branch.branchId && { branch: branch.branchId }),
                                }).toString(),
                              }}
                            >
                              {t('marketingOwner.individual')}
                            </Link>
                          </Button>
                        )}
                      </>
                    )}
                    {tab === 'balances' && data.loyalty && (
                      <>
                        <dl>
                          <Detail
                            label={t(
                              api.programType === 'STAMPS'
                                ? 'owner.totalStampBalance'
                                : 'owner.totalBalance',
                            )}
                            value={formatInteger(data.loyalty.points_balance, api.language)}
                          />
                        </dl>
                        <p className="text-sm text-muted-foreground">{t('owner.balanceScope')}</p>
                        <h2 className="font-semibold">{t('owner.branchBalances')}</h2>
                        {data.loyalty.branch_balances.length ? (
                          <dl className="grid gap-3 sm:grid-cols-2">
                            {data.loyalty.branch_balances.map((balance) => (
                              <Detail
                                key={balance.branch_id}
                                label={detailBranch(data, balance.branch_id, api.language)}
                                value={formatInteger(balance.points_balance, api.language)}
                              />
                            ))}
                          </dl>
                        ) : (
                          <p>{t('owner.noBranchBalances')}</p>
                        )}
                      </>
                    )}
                    {tab === 'card' && (
                      <>
                        <p>{t(data.is_active ? 'owner.cardActive' : 'owner.cardInactive')}</p>
                        <CardCode code={data.loyalty_code} />
                        <CustomerWalletStatus customerId={data.id} />
                        {data.is_active && canRecover && (
                          <Button
                            className="justify-self-start"
                            variant="outline"
                            onClick={() => setRecovery(true)}
                          >
                            {t('owner.recover')}
                          </Button>
                        )}
                      </>
                    )}
                  </section>
                )
              }
            </WorkspaceTabs>
            {recovery && canRecover && (
              <Suspense fallback={<AsyncContent state="loading" />}>
                <RecoveryDialog key={data.id} customer={data} close={() => setRecovery(false)} />
              </Suspense>
            )}
          </>
        )}
      </QuerySection>
    </div>
  )
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="font-semibold wrap-anywhere">
        <bdi>{value}</bdi>
      </dd>
    </div>
  )
}

function CustomerWalletStatus({ customerId }: { customerId: string }) {
  const api = useOwnerApi()
  const { t } = useTranslation()
  const query = useQuery<Schema['WalletStatus'], ApiError>({
    queryKey: [...api.key, 'customers', 'wallet', customerId],
    queryFn: ({ signal }) => api.request(`/my/customers/${customerId}/wallet`, { signal }),
  })
  return (
    <QuerySection query={query}>
      {({ pass_created_at, device_registration_reported, google }) => (
        <dl className="grid gap-3 sm:grid-cols-2">
          <Detail
            label={t('owner.walletApple')}
            value={t(
              device_registration_reported
                ? 'owner.walletRegistrationReported'
                : pass_created_at
                  ? 'owner.walletPrepared'
                  : 'owner.walletNoRecord',
            )}
          />
          <Detail
            label={t('owner.walletGoogle')}
            value={t(
              google.last_reported_has_users
                ? 'owner.walletSavedReported'
                : google.object_provisioned
                  ? 'owner.walletProvisioned'
                  : google.object_created_at
                    ? 'owner.walletPrepared'
                    : 'owner.walletNoRecord',
            )}
          />
        </dl>
      )}
    </QuerySection>
  )
}

function detailBranch(
  customer: Customer,
  branchId: string,
  language: ReturnType<typeof useOwnerApi>['language'],
) {
  const branch = customer.branch_names?.[branchId]
  return branch
    ? (businessText({ ar: branch.name_ar, en: branch.name_en, legacy: branch.name }, language)
        ?.text ?? branch.name)
    : '—'
}
