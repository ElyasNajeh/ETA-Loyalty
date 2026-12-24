import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { useMerchant } from '@/features/merchants/api'
import { merchantName, translatedField } from '@/features/merchants/data-format'
import { PageHeader, StatusBadge } from '@/features/merchants/presentation'
import { usePreferences } from '@/features/preferences/context'
import type { ApiError } from '@/lib/api/errors'
import { formatInteger } from '@/lib/format'
import {
  base,
  branchBillingPath,
  merchantBillingApi,
  type PageResult,
  type Period,
  type Pricing,
  type Workspace,
  useBillingApi,
} from './api'
import { date, money } from './format'
import { Metrics, QuerySection } from './list-ui'
import { PaidForm } from './paid-form'
import { ReceiptButton } from './receipt-button'
import { TrialForm } from './trial-form'

export function Component() {
  const { merchantId = '', branchId = '' } = useParams()
  const api = useBillingApi()
  const query = useQuery<Workspace, ApiError>({
    queryKey: [...api.merchant(merchantId), 'branch', branchId],
    queryFn: ({ signal }) =>
      api.request(`${merchantBillingApi(merchantId)}/branches/${branchId}`, { signal }),
  })
  return (
    <QuerySection query={query}>
      {(workspace) => <BranchCoverage merchant={merchantId} workspace={workspace} />}
    </QuerySection>
  )
}

function BranchCoverage({ merchant, workspace }: { merchant: string; workspace: Workspace }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const api = useBillingApi()
  const client = useQueryClient()
  const { data: company } = useMerchant(merchant)
  const [action, setAction] = useState<'paid' | 'trial' | 'extension'>()
  const [receipt, setReceipt] = useState<string>()
  const branch = workspace.branch
  const name = translatedField(branch.name, branch.name_ar, branch.name_en, language) ?? branch.name
  const path = branchBillingPath(merchant, branch.id)
  const current = workspace.period
  const pricing = useQuery<Pricing, ApiError>({
    queryKey: api.prices,
    enabled: action === 'trial',
    queryFn: ({ signal }) => api.request(`${base}/settings`, { signal }),
  })
  const future = useQuery<PageResult<Period>, ApiError>({
    queryKey: [...api.periods, 'future', merchant, branch.id],
    enabled: Boolean(workspace.prepaid_starts_at),
    queryFn: ({ signal }) =>
      api.request(`${base}/periods`, {
        signal,
        params: {
          merchant_id: merchant,
          branch_id: branch.id,
          scheduled: true,
          sort_direction: 'asc',
        },
      }),
  })

  function saved(message: string) {
    setAction(undefined)
    toast.success(message)
    for (const queryKey of [
      api.merchant(merchant),
      api.periods,
      api.payments,
      api.statusLists,
      api.summary,
    ])
      void client.invalidateQueries({ queryKey })
  }

  return (
    <div className="grid gap-4">
      <PageHeader
        title={name}
        description={company ? merchantName(company, language) : undefined}
      />
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge active={branch.is_active} />
        {!workspace.merchant_active && (
          <span className="text-sm">{t('billing.merchantDisabled')}</span>
        )}
        <span className="font-semibold">{t(`billing.branchStatus.${workspace.status}`)}</span>
      </div>
      {current && (
        <Metrics
          values={[
            [t('billing.planLabel'), t(`billing.plan.${current.subscription_type}`)],
            [t('billing.starts'), date(current.starts_at, language)],
            [t('billing.expires'), date(current.expires_at, language)],
            [t('billing.daysRemaining'), formatInteger(workspace.remaining_days ?? 0, language)],
            [
              t('billing.finalPrice'),
              current.branch_count === 1
                ? money(current.final_price, language)
                : t('billing.sharedHistorical'),
            ],
          ]}
        />
      )}
      {!action && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setAction('paid')}>
            {t(workspace.purchase_type === 'RENEWAL' ? 'billing.renew' : 'billing.activate')}
          </Button>
          {workspace.trial_allowed && (
            <Button variant="outline" onClick={() => setAction('trial')}>
              {t('billing.grantTrial')}
            </Button>
          )}
          {workspace.extension_allowed && (
            <Button variant="outline" onClick={() => setAction('extension')}>
              {t('billing.extendTrial')}
            </Button>
          )}
        </div>
      )}
      {action === 'paid' && (
        <PaidForm
          merchant={merchant}
          branch={branch.id}
          today={workspace.business_date}
          paymentType={workspace.purchase_type}
          close={() => setAction(undefined)}
          onSaved={(result) => {
            setReceipt(result.payment.id)
            saved(t('billing.paymentSaved'))
          }}
        />
      )}
      {(action === 'trial' || action === 'extension') &&
        (action === 'trial' ? (
          <QuerySection query={pricing}>
            {(settings) => (
              <TrialForm
                merchant={merchant}
                branch={branch.id}
                extending={false}
                days={settings.default_trial_days}
                close={() => setAction(undefined)}
                onSaved={() => saved(t('billing.trialSaved'))}
              />
            )}
          </QuerySection>
        ) : (
          <TrialForm
            merchant={merchant}
            branch={branch.id}
            extending
            days={1}
            close={() => setAction(undefined)}
            onSaved={() => saved(t('billing.trialSaved'))}
          />
        ))}
      {receipt && (
        <div>
          <ReceiptButton payment={receipt} />
        </div>
      )}
      <section className="account-card grid gap-2">
        <h2 className="font-bold">{t('billing.prepaidPeriods')}</h2>
        {workspace.prepaid_starts_at ? (
          <QuerySection query={future}>
            {(result) => (
              <>
                <ul className="divide-y divide-border">
                  {result.items.map((item) => (
                    <li key={item.id} className="flex flex-wrap items-center gap-3 py-2">
                      <strong>{t(`billing.plan.${item.subscription_type}`)}</strong>
                      <bdi>
                        {date(item.starts_at, language)} – {date(item.expires_at, language)}
                      </bdi>
                    </li>
                  ))}
                </ul>
                <Link className="font-semibold underline" to={`${path}/history`}>
                  {t('billing.history')}
                </Link>
              </>
            )}
          </QuerySection>
        ) : (
          <p className="text-sm text-muted-foreground">{t('billing.noPrepaid')}</p>
        )}
      </section>
    </div>
  )
}
