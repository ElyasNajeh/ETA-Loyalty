import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useOutletContext, useParams } from 'react-router'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { validEntityId } from '@/features/auth/contracts'
import { FormFailure } from '@/features/auth/form-controls'
import {
  hasCoverage,
  useOwnerApi,
  useOwnerEntitlement,
  type Schema,
} from '@/features/merchant-workspace/api'
import { WorkspaceTabs } from '@/features/merchant-workspace/workspace-tabs'
import { Metrics, QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { businessText, formatDate, formatInteger } from '@/lib/format'
import { useSubmissionLock } from '@/lib/forms'
import { campaignBranchNames, campaignTitle, type CampaignDetail } from './api'
import { Notifications } from './page'
import { AudienceCounts, MessagePreview } from './preview'

const tabs = ['overview', 'message', 'audience', 'delivery', 'history'] as const

export function Component() {
  const { id } = useParams()
  const api = useOwnerApi()
  const { t } = useTranslation()
  const query = useQuery<CampaignDetail, ApiError>({
    queryKey: [...api.key, 'marketing', 'campaign', id],
    queryFn: ({ signal }) => api.request(`/my/marketing/campaigns/${id}`, { signal }),
    enabled: validEntityId(id),
  })
  if (!validEntityId(id)) return <p role="alert">{t('feedback.notFoundTitle')}</p>
  return (
    <QuerySection query={query}>
      {(campaign) => <Detail key={campaign.id} campaign={campaign} />}
    </QuerySection>
  )
}

function Detail({ campaign }: { campaign: CampaignDetail }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const { search } = useLocation()
  const cache = useQueryClient()
  const coverage = useOwnerEntitlement()
  const branding = useOutletContext<WorkspaceBranding>()
  const [confirm, setConfirm] = useState(false)
  const [pending, setPending] = useState(false)
  const [problem, setProblem] = useState<ApiError>()
  const lock = useSubmissionLock()
  const editable = hasCoverage(coverage.data?.status)
  const params = new URLSearchParams(search)
  params.set('tab', 'campaigns')
  const title = businessText(
    { ar: campaign.title_ar, en: campaign.title_en, legacy: campaign.title },
    api.language,
  )?.text
  const message = businessText(
    { ar: campaign.message_ar, en: campaign.message_en, legacy: campaign.message },
    api.language,
  )?.text
  const delivery = campaign.delivery_provider ?? 'GOOGLE'
  const count = (value: number | undefined) => formatInteger(value ?? 0, api.language)
  return (
    <div className="grid min-w-0 gap-4">
      <Link
        className="text-link underline"
        to={{ pathname: '/merchant/marketing', search: params.toString() }}
      >
        {t('marketingOwner.tab.campaigns')}
      </Link>
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-bold wrap-anywhere" dir="auto">
          {campaignTitle(campaign, api.language)}
        </h1>
        <p className="text-sm text-muted-foreground">
          {t(`marketingOwner.source.${campaign.source ?? 'MANUAL'}`)}
        </p>
        <span className="rounded-md bg-muted px-3 py-1 text-sm">
          {t(`marketingOwner.status.${campaign.status}`)}
        </span>
      </header>
      <WorkspaceTabs
        items={tabs}
        initial="overview"
        label="workspace.marketing"
        tabLabel={(tab) => t(`marketingOwner.detail.${tab}`)}
      >
        {(tab) =>
          tab === 'overview' ? (
            <section className="workspace-panel grid min-w-0 gap-3">
              <dl className="grid gap-2">
                <div>
                  <dt>{t('owner.created')}</dt>
                  <dd>{formatDate(campaign.created_at, api.language, true)}</dd>
                </div>
                {([campaign.scheduled_at, campaign.started_at, campaign.completed_at] as const).map(
                  (instant, index) =>
                    instant && (
                      <div key={index}>
                        <dt>
                          {t(
                            [
                              'marketingOwner.scheduledAt',
                              'marketingOwner.startedAt',
                              'marketingOwner.completedAt',
                            ][index] ?? 'marketingOwner.completedAt',
                          )}
                        </dt>
                        <dd>{formatDate(instant, api.language, true)}</dd>
                      </div>
                    ),
                )}
              </dl>
              <FormFailure error={problem} />
              <div className="flex flex-wrap gap-2">
                {editable && campaign.status === 'DRAFT' && (
                  <Button asChild>
                    <Link to={{ pathname: `/merchant/marketing/${campaign.id}/edit`, search }}>
                      {t('marketingOwner.edit')}
                    </Link>
                  </Button>
                )}
                {editable && (campaign.status === 'DRAFT' || campaign.status === 'SCHEDULED') && (
                  <Button variant="outline" disabled={pending} onClick={() => setConfirm(true)}>
                    {t('marketingOwner.cancelCampaign')}
                  </Button>
                )}
              </div>
            </section>
          ) : tab === 'message' ? (
            <MessagePreview
              merchant={branding?.merchantName ?? t('workspace.merchant')}
              title={title ?? ''}
              message={message ?? ''}
              delivery={delivery}
            />
          ) : tab === 'audience' ? (
            <Audience campaign={campaign} />
          ) : tab === 'delivery' ? (
            <>
              {(['GOOGLE', 'APPLE'] as const)
                .filter((provider) => delivery === 'BOTH' || delivery === provider)
                .map((provider) => {
                  const counts = provider === 'APPLE' ? campaign.apple : campaign.google
                  return (
                    <section key={provider} className="grid gap-2">
                      <h2 className="font-semibold">{t(`marketingOwner.provider.${provider}`)}</h2>
                      <Metrics
                        values={[
                          [t('marketingOwner.accepted'), count(counts?.accepted)],
                          [t('marketingOwner.pending'), count(counts?.pending)],
                          [t('marketingOwner.failed'), count(counts?.failed)],
                          [t('marketingOwner.skipped'), count(counts?.skipped)],
                        ]}
                      />
                    </section>
                  )
                })}
              <p className="text-sm text-muted-foreground">
                {t('marketingOwner.deviceLimitations')}
              </p>
              <Notifications campaignId={campaign.id} />
            </>
          ) : (
            <History id={campaign.id} />
          )
        }
      </WorkspaceTabs>
      <ConfirmDialog
        open={confirm}
        title={t('marketingOwner.cancelCampaign')}
        description={t('marketingOwner.cancelHelp')}
        confirmLabel={t('marketingOwner.cancelCampaign')}
        onCancel={() => setConfirm(false)}
        onConfirm={() => {
          setConfirm(false)
          void lock(async () => {
            setProblem(undefined)
            setPending(true)
            try {
              await api.request(`/my/marketing/campaigns/${campaign.id}/cancel`, { method: 'POST' })
              void cache.invalidateQueries({ queryKey: [...api.key, 'marketing'] })
              void cache.invalidateQueries({ queryKey: [...api.key, 'analytics', 'marketing'] })
              toast.success(t('marketingOwner.cancelled'))
            } catch (failure) {
              const error = normalizeApiError(failure)
              if (error.kind !== 'cancelled') setProblem(error)
            } finally {
              setPending(false)
            }
          })
        }}
      />
    </div>
  )
}

function Audience({ campaign }: { campaign: CampaignDetail }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const preview = useQuery<Schema['AudiencePreview'], ApiError>({
    queryKey: [...api.key, 'marketing', 'preview', campaign.id],
    queryFn: ({ signal }) =>
      api.request(`/my/marketing/campaigns/${campaign.id}/preview`, { signal }),
  })
  const filters = campaign.audience_filters
  return (
    <section className="workspace-panel grid gap-3">
      <h2 className="font-semibold">{t('marketingOwner.step.audience')}</h2>
      <p>{t(`marketingOwner.target.${campaign.target_type}`)}</p>
      <ul>
        {campaignBranchNames(campaign, api.language).map((name, index) => (
          <li key={`${name}:${index}`}>
            <bdi>{name}</bdi>
          </li>
        ))}
      </ul>
      {(
        [
          'registered_from',
          'registered_to',
          'activity_from',
          'inactive_since',
          'minimum_visits',
          'minimum_points',
        ] as const
      ).map((field) => {
        const value = filters?.[field]
        return value == null ? null : (
          <p key={field}>
            {t(
              field === 'minimum_points'
                ? 'marketingOwner.field.minimum_balance'
                : `marketingOwner.field.${field}`,
            )}{' '}
            <bdi>{field.startsWith('minimum') ? formatInteger(value, api.language) : value}</bdi>
          </p>
        )
      })}
      {filters?.birthday && <p>{t(`marketingOwner.birthdayType.${filters.birthday}`)}</p>}
      {filters?.upcoming_days && (
        <p>
          {t('marketingOwner.field.upcoming_days')}{' '}
          <bdi>{formatInteger(filters.upcoming_days, api.language)}</bdi>
        </p>
      )}
      <QuerySection query={preview}>
        {(data) => <AudienceCounts data={data} language={api.language} />}
      </QuerySection>
    </section>
  )
}

function History({ id }: { id: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const [page, setPage] = useState(1)
  const query = useQuery<Schema['PaginatedResponse_CampaignEvent_'], ApiError>({
    queryKey: [...api.key, 'marketing', 'events', id, page],
    queryFn: ({ signal }) =>
      api.request(`/my/marketing/campaigns/${id}/events`, { signal, params: { page } }),
    placeholderData: keepPreviousData,
  })
  return (
    <section className="workspace-panel grid gap-3">
      <QuerySection query={query}>
        {(data) => (
          <>
            {data.items.length ? (
              <ul className="divide-y divide-border">
                {data.items.map((event) => (
                  <li
                    key={event.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-2"
                  >
                    <span>
                      {t(`marketingOwner.event.${event.action.split('.').at(-1)}`, {
                        defaultValue: t('marketingOwner.event.generic'),
                      })}
                    </span>
                    <time dateTime={event.created_at}>
                      {formatDate(event.created_at, api.language, true)}
                    </time>
                  </li>
                ))}
              </ul>
            ) : (
              <p>{t('billing.noRecords')}</p>
            )}
            {data.total_pages > 1 && (
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                  {t('owner.previous')}
                </Button>
                <Button
                  variant="outline"
                  disabled={page >= data.total_pages}
                  onClick={() => setPage(page + 1)}
                >
                  {t('owner.next')}
                </Button>
              </div>
            )}
          </>
        )}
      </QuerySection>
    </section>
  )
}
