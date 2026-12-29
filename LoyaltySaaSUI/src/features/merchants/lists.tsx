import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { DataTable, type DataColumn } from '@/components/shared/data-table'
import {
  ActiveFilters,
  AdvancedFilters,
  FilterBar,
  ListSelect,
  SearchInput,
} from '@/components/shared/list-controls'
import { useListControls } from '@/hooks/use-list-controls'
import { Button } from '@/components/ui/button'
import { usePreferences } from '@/features/preferences/context'
import { ApiError } from '@/lib/api/errors'
import { formatDate } from '@/lib/format'
import {
  branchApi,
  merchantApi,
  merchantPath,
  merchantsPath,
  useMerchantsApi,
  validId,
  type Branch,
  type BranchPage,
  type Merchant,
  type MerchantPage,
} from './api'
import { MerchantLogo, PageHeader, StatusAction, StatusBadge } from './presentation'
import { merchantName, translatedField } from './data-format'

const merchantSorts = ['created_at', 'name', 'slug'] as const
const branchSorts = ['created_at', 'name'] as const

function ListFilters({
  list,
  sorts,
  businessType,
}: {
  list: ReturnType<typeof useListControls<string>>
  sorts: readonly (typeof merchantSorts)[number][]
  businessType?: string
}) {
  const { t } = useTranslation()
  const filters = [
    ...(list.search
      ? [{ id: 'search', label: list.search, clear: () => list.setCriterion('search', '') }]
      : []),
    ...(list.active !== undefined
      ? [
          {
            id: 'is_active',
            label: t(list.active ? 'manage.active' : 'manage.inactive'),
            clear: () => list.setCriterion('is_active', ''),
          },
        ]
      : []),
    ...(businessType
      ? [
          {
            id: 'business_type',
            label: businessType,
            clear: () => list.setCriterion('business_type', ''),
          },
        ]
      : []),
  ]
  return (
    <>
      <FilterBar>
        <SearchInput
          value={list.search}
          label={t('manage.search')}
          onChange={(value) => list.setCriterion('search', value)}
        />
        <ListSelect
          value={list.active === undefined ? '' : String(list.active)}
          label={t('manage.statusLabel')}
          options={[
            ['', t('manage.allStatuses')],
            ['true', t('manage.active')],
            ['false', t('manage.inactive')],
          ]}
          onChange={(value) => list.setCriterion('is_active', value)}
        />
        <ListSelect
          value={list.sort}
          label={t('manage.sortBy')}
          options={sorts.map((sort) => [sort, t(`manage.sort.${sort}`)])}
          onChange={(value) => list.setCriterion('sort_by', value)}
        />
        <ListSelect
          value={list.direction}
          label={t('manage.direction')}
          options={[
            ['asc', t('manage.ascending')],
            ['desc', t('manage.descending')],
          ]}
          onChange={(value) => list.setCriterion('sort_direction', value)}
        />
        {businessType !== undefined && (
          <AdvancedFilters
            fields={[
              {
                name: 'business_type',
                label: t('manage.businessType'),
                value: businessType,
                limit: 120,
              },
            ]}
            apply={list.setCriteria}
          />
        )}
      </FilterBar>
      <ActiveFilters
        filters={filters}
        reset={list.reset}
        canReset={['sort_by', 'sort_direction', 'page_size'].some((key) => list.params.has(key))}
      />
    </>
  )
}

function useCorrectPage(
  totalPages: number | undefined,
  requested: number,
  setCriterion: (key: string, value: string, replace?: boolean) => void,
) {
  useEffect(() => {
    if (totalPages === undefined || requested <= Math.max(1, totalPages)) return
    setCriterion('page', String(Math.max(1, totalPages)), true)
  }, [requested, setCriterion, totalPages])
}

export function MerchantList() {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const list = useListControls(merchantSorts, 'created_at')
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const businessType = (list.params.get('business_type') ?? '').trim().slice(0, 120)
  const params = {
    search: list.search || undefined,
    business_type: businessType || undefined,
    is_active: list.active,
    page: list.pagination.pageIndex + 1,
    page_size: list.pagination.pageSize,
    sort_by: list.sort,
    sort_direction: list.direction,
    sort_language: list.sort === 'name' ? language : undefined,
  }
  const query = useQuery<MerchantPage, ApiError>({
    queryKey: [...api.lists, params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request('/merchants', { params, signal }),
  })
  useCorrectPage(
    query.isPlaceholderData ? undefined : query.data?.total_pages,
    params.page,
    list.setCriterion,
  )

  const columns: DataColumn<Merchant>[] = [
    {
      id: 'name',
      header: t('manage.merchant'),
      cell: ({ row: { original } }) => (
        <Link
          className="flex min-w-0 items-center gap-2 font-semibold underline-offset-4 hover:underline"
          to={merchantPath(original.id)}
        >
          <MerchantLogo merchant={original} name="" />
          <bdi className="min-w-0 wrap-anywhere">{merchantName(original, language)}</bdi>
        </Link>
      ),
    },
    {
      id: 'type',
      header: t('manage.businessType'),
      cell: ({ row: { original } }) => (
        <bdi>
          {translatedField(
            original.business_type,
            original.business_type_ar,
            original.business_type_en,
            language,
          ) ?? t('manage.unavailableValue')}
        </bdi>
      ),
    },
    {
      id: 'contact',
      header: t('manage.contact'),
      cell: ({ row: { original } }) => (
        <div className="grid">
          <bdi>{original.email || original.phone || t('manage.unavailableValue')}</bdi>
          {original.email && original.phone && <bdi>{original.phone}</bdi>}
        </div>
      ),
    },
    {
      id: 'status',
      header: t('manage.statusLabel'),
      cell: ({ row: { original } }) => <StatusBadge active={original.is_active} />,
    },
    {
      id: 'created_at',
      header: t('manage.sort.created_at'),
      cell: ({ row: { original } }) => (
        <time dateTime={original.created_at}>{formatDate(original.created_at, language)}</time>
      ),
    },
    {
      id: 'actions',
      header: t('manage.actions'),
      cell: ({ row: { original } }) => (
        <div className="flex flex-wrap items-center gap-1">
          <Button asChild variant="ghost" className="px-2 text-xs">
            <Link to={merchantPath(original.id)}>{t('manage.viewDetails')}</Link>
          </Button>
          <Button asChild variant="ghost" className="px-2 text-xs">
            <Link to={`${merchantPath(original.id)}/edit`}>{t('manage.edit')}</Link>
          </Button>
          <StatusAction
            scope="merchant"
            active={original.is_active}
            onChange={async (is_active) => {
              const updated = await api.request<Merchant>(`${merchantApi(original.id)}/status`, {
                method: 'PUT',
                data: { is_active },
              })
              cache.setQueryData(api.detail(original.id), updated)
              await cache.invalidateQueries({ queryKey: api.lists })
            }}
          />
        </div>
      ),
    },
  ]
  return (
    <>
      <PageHeader
        title={t('workspace.merchants')}
        description={t('manage.merchantsDescription')}
        action={
          <Button asChild>
            <Link to={`${merchantsPath}/new`}>
              <Plus size={18} aria-hidden="true" />
              {t('manage.addMerchant')}
            </Link>
          </Button>
        }
      />
      <section className="account-card management-panel">
        <ListFilters list={list} sorts={merchantSorts} businessType={businessType} />
        <DataTable
          columns={columns}
          result={query.data}
          pending={query.isFetching}
          error={query.error ?? undefined}
          retry={() => void query.refetch()}
          pagination={list.pagination}
          onPageChange={(page) => list.setCriterion('page', String(page))}
          onPageSize={(size) => list.setCriterion('page_size', String(size))}
          filtered={list.filtered || Boolean(businessType)}
          emptyTitle={t('manage.noMerchants')}
          emptyDescription={t('manage.noMerchantsDescription')}
          label={t('workspace.merchants')}
          sortColumn={list.sort}
          sortDirection={list.direction}
        />
      </section>
    </>
  )
}

export function BranchList({ merchantId }: { merchantId: string }) {
  const { t } = useTranslation()
  const {
    preferences: { language },
  } = usePreferences()
  const list = useListControls(branchSorts, 'created_at')
  const api = useMerchantsApi()
  const cache = useQueryClient()
  const path = `${merchantPath(merchantId)}/branches`
  const params = {
    search: list.search || undefined,
    is_active: list.active,
    page: list.pagination.pageIndex + 1,
    page_size: list.pagination.pageSize,
    sort_by: list.sort,
    sort_direction: list.direction,
    sort_language: list.sort === 'name' ? language : undefined,
  }
  const query = useQuery<BranchPage, ApiError>({
    queryKey: [...api.branches(merchantId), params],
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => api.request(branchApi(merchantId), { params, signal }),
  })
  useCorrectPage(
    query.isPlaceholderData ? undefined : query.data?.total_pages,
    params.page,
    list.setCriterion,
  )
  const columns: DataColumn<Branch>[] = [
    {
      id: 'name',
      header: t('workspace.branch'),
      cell: ({ row: { original } }) => (
        <bdi className="font-semibold">
          {translatedField(original.name, original.name_ar, original.name_en, language) ??
            t('manage.unavailableValue')}
        </bdi>
      ),
    },
    {
      id: 'address',
      header: t('manage.address'),
      cell: ({ row: { original } }) => (
        <bdi>
          {translatedField(original.address, original.address_ar, original.address_en, language) ??
            t('manage.unavailableValue')}
        </bdi>
      ),
    },
    {
      id: 'contact',
      header: t('manage.phone'),
      cell: ({ row }) => <bdi>{row.original.phone ?? t('manage.unavailableValue')}</bdi>,
    },
    {
      id: 'location',
      header: t('manage.coordinates'),
      cell: ({ row: { original } }) =>
        original.latitude != null && original.longitude != null ? (
          <bdi dir="ltr">
            {original.latitude}, {original.longitude}
          </bdi>
        ) : (
          t('manage.unavailableValue')
        ),
    },
    {
      id: 'status',
      header: t('manage.statusLabel'),
      cell: ({ row }) => <StatusBadge active={row.original.is_active} />,
    },
    {
      id: 'actions',
      header: t('manage.actions'),
      cell: ({ row: { original } }) => (
        <div className="flex flex-wrap items-center gap-1">
          <Button asChild variant="ghost" className="px-2 text-xs">
            <Link to={`${path}/${original.id}/edit`}>{t('manage.edit')}</Link>
          </Button>
          <StatusAction
            scope="branch"
            active={original.is_active}
            onChange={async (is_active) => {
              const updated = await api.request<Branch>(
                `${branchApi(merchantId, original.id)}/status`,
                { method: 'PUT', data: { is_active } },
              )
              cache.setQueryData(api.branch(merchantId, original.id), updated)
              await cache.invalidateQueries({ queryKey: api.branches(merchantId) })
            }}
          />
        </div>
      ),
    },
  ]
  return (
    <section className="account-card management-panel">
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-bold">{t('manage.branches')}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t('manage.branchCoverageHelp')}</p>
        </div>
        <Button asChild>
          <Link to={`${path}/new`}>
            <Plus size={18} aria-hidden="true" />
            {t('manage.addBranch')}
          </Link>
        </Button>
      </div>
      <ListFilters list={list} sorts={branchSorts} />
      <DataTable
        columns={columns}
        result={query.data}
        pending={query.isFetching}
        error={query.error ?? undefined}
        retry={() => void query.refetch()}
        pagination={list.pagination}
        onPageChange={(page) => list.setCriterion('page', String(page))}
        onPageSize={(size) => list.setCriterion('page_size', String(size))}
        filtered={list.filtered}
        emptyTitle={t('manage.noBranches')}
        emptyDescription={t('manage.noBranchesDescription')}
        label={t('manage.branches')}
        sortColumn={list.sort}
        sortDirection={list.direction}
      />
    </section>
  )
}

export function MerchantBranches() {
  const { merchantId = '' } = useParams()
  return validId(merchantId) ? <BranchList key={merchantId} merchantId={merchantId} /> : null
}
