import { PhoneCountryField } from '@/components/shared/phone-country-field'
import {
  customerPhone,
  defaultPhoneCountry,
  normalizeCustomerPhone,
  phoneCountry,
  validCustomerPhone,
} from '@/lib/customer-phone'
import { VoucherValue, VoucherConversion } from '@/components/shared/voucher-value'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { EntityPicker } from '@/components/shared/entity-picker'
import { AsyncContent } from '@/components/shared/async-content'
import { LoadingButton } from '@/components/shared/loading-button'
import { WorkspaceDialog } from '@/components/shared/workspace-dialog'
import { TextField } from '@/components/shared/text-field'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import type { PageResult } from '@/components/shared/data-table'
import { staffCan } from './staff-access'
import { FormFailure } from '@/features/auth/form-controls'
import { accountFields } from '@/features/auth/profile-schema'
import { dateValue } from '@/features/dashboard/period'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { ApiError, normalizeApiError } from '@/lib/api/errors'
import { businessText, businessTimeZone, formatCurrency, formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useOwnerApi, type Schema } from './api'
import {
  amountUnits,
  loyaltyActionLabel,
  validPurchaseAmount,
  validRulePoints,
} from './loyalty-input'

type Action = 'scan' | 'register' | 'earn' | 'redeem'
type Customer = Schema['CustomerIdentity']
type Request = ReturnType<typeof useOwnerApi>['request']
type Run = (task: () => Promise<void>) => Promise<void>
const Camera = lazy(() => import('./camera'))
const cardCode = /^[a-f0-9]{32}$/i
const codeSchema = z
  .object({
    loyalty_code: z.string(),
    phoneCountry,
  })
  .check(
    z.refine(
      ({ loyalty_code: input, phoneCountry: country }) =>
        cardCode.test(input.trim()) || Boolean(normalizeCustomerPhone(input, country)),
      { path: ['loyalty_code'], error: 'owner.invalidLookup' },
    ),
  )
const registration = z
  .object({
    full_name: accountFields.full_name,
    phone: customerPhone,
    phoneCountry,
    date_of_birth: z.string().check(
      z.refine(
        (value) =>
          !value ||
          (Number.isFinite(dateValue(value)) &&
            value >= '0001-01-01' &&
            value <=
              new Intl.DateTimeFormat('sv-SE', {
                timeZone: businessTimeZone,
                dateStyle: 'short',
              }).format(new Date())),
        'monitor.birthDateInvalid',
      ),
    ),
  })
  .check(z.refine(validCustomerPhone, { path: ['phone'], error: 'monitor.phoneFormat' }))

export default function Operations({
  action,
  branchId,
  close,
  initialCustomer,
  rewardId,
  programType,
}: {
  action: Action
  branchId: string
  close: () => void
  initialCustomer?: Customer
  rewardId?: string
  programType?: Schema['ProgramType'] | null
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const identity = useIdentity()
  const earn = staffCan(identity, 'earn')
  const redeem = staffCan(identity, 'redeem')
  const cache = useQueryClient()
  const [mode, setMode] = useState(action)
  const [customer, setCustomer] = useState(initialCustomer)
  const [error, setError] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const lock = useSubmissionLock()

  const run: Run = (task) =>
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

  function success(transaction?: Schema['TransactionResponse']) {
    for (const key of [
      'dashboard',
      'customers',
      'transactions',
      'analytics',
      'rewards',
      'wallet',
      'reward-preview',
    ]) {
      void cache.invalidateQueries({ queryKey: [...api.key, key] })
    }
    const balance = transaction?.balance_after
    toast.success(t(mode === 'register' ? 'owner.customerCreated' : 'owner.transactionSaved'), {
      description:
        balance === undefined
          ? undefined
          : t('owner.confirmedBalance', {
              balance: formatInteger(balance, api.language),
              unit: t(`owner.unit.${transaction?.program_type ?? 'POINTS'}`),
            }),
    })
    close()
  }

  return (
    <WorkspaceDialog
      title={t(loyaltyActionLabel(mode, programType ?? api.programType))}
      close={close}
      pending={pending}
      className="max-h-[calc(100dvh-2rem)] w-[calc(100%-1.5rem)] max-w-xl"
    >
      <div className="grid min-w-0 gap-4">
        {mode === 'register' ? (
          <Register
            request={api.request}
            branchId={branchId}
            run={run}
            pending={pending}
            success={success}
          />
        ) : !customer ? (
          <Lookup
            redeemOnly={!earn}
            request={api.request}
            run={run}
            pending={pending}
            onCustomer={setCustomer}
          />
        ) : (
          <>
            <p className="font-semibold">
              <bdi>{customer.full_name}</bdi>
            </p>
            {mode === 'scan' && (
              <div className="flex flex-wrap gap-2">
                {earn && (
                  <Button onClick={() => setMode('earn')}>
                    {t(loyaltyActionLabel('earn', programType ?? api.programType))}
                  </Button>
                )}
                {redeem && (
                  <Button variant="outline" onClick={() => setMode('redeem')}>
                    {t(loyaltyActionLabel('redeem', programType ?? api.programType))}
                  </Button>
                )}
              </div>
            )}
            {mode === 'earn' && earn && (
              <Earn
                customer={customer}
                branchId={branchId}
                run={run}
                pending={pending}
                error={error}
                success={success}
              />
            )}
            {mode === 'redeem' && redeem && (
              <Redeem
                rewardId={rewardId}
                customer={customer}
                branchId={branchId}
                run={run}
                pending={pending}
                error={error}
                success={success}
              />
            )}
          </>
        )}
        <FormFailure error={error} />
        {error &&
          (error.kind === 'network' ||
            error.kind === 'timeout' ||
            (error.info.status ?? 0) >= 500) && (
            <p className="text-sm text-muted-foreground">{t('owner.uncertain')}</p>
          )}
        <Button variant="outline" disabled={pending} onClick={close}>
          {t('actions.cancel')}
        </Button>
      </div>
    </WorkspaceDialog>
  )
}

export function Lookup({
  request,
  redeemOnly = false,
  run,
  pending,
  onCustomer,
}: {
  request: Request
  redeemOnly?: boolean
  run: Run
  pending: boolean
  onCustomer: (customer: Customer) => void
}) {
  const { t } = useTranslation()
  const [camera, setCamera] = useState(false)
  const form = useValidatedForm(codeSchema, { loyalty_code: '', phoneCountry: defaultPhoneCountry })
  const { setValue } = form
  const scanned = useCallback(
    (code: string) => {
      setValue('loyalty_code', code, { shouldValidate: true })
      setCamera(false)
    },
    [setValue],
  )
  return (
    <form
      className="grid gap-3"
      noValidate
      onSubmit={form.handleSubmit(({ loyalty_code, phoneCountry: country }) =>
        run(async () => {
          const input = loyalty_code.trim()
          const data = cardCode.test(input)
            ? { loyalty_code: input.toLowerCase() }
            : { phone: normalizeCustomerPhone(input, country) ?? input }
          if (!redeemOnly) {
            onCustomer(
              await request<Customer>('/my/loyalty/customer-lookup', { method: 'POST', data }),
            )
            return
          }
          const result = await request<PageResult<Customer>>('/my/rewards/customer-lookup', {
            method: 'POST',
            data: { ...data, page_size: 1 },
          })
          if (!result.items[0]) throw new ApiError('http', 'api.notFound', { status: 404 })
          onCustomer(result.items[0])
        }),
      )}
    >
      <Button variant="outline" disabled={pending} onClick={() => setCamera(!camera)}>
        {t(camera ? 'owner.stopCamera' : 'owner.startCamera')}
      </Button>
      {camera && (
        <Suspense fallback={<AsyncContent state="loading" />}>
          <Camera onCode={scanned} />
        </Suspense>
      )}
      <PhoneCountryField field={form.register('phoneCountry')} />
      <TextField
        label={t('owner.cardOrPhone')}
        field={form.register('loyalty_code')}
        description={t('monitor.phoneHelp')}
        required
        dir="ltr"
        autoComplete="off"
        error={form.formState.errors.loyalty_code?.message}
      />
      <LoadingButton type="submit" pending={pending}>
        {t('owner.findCustomer')}
      </LoadingButton>
    </form>
  )
}

function Register({
  request,
  branchId,
  run,
  pending,
  success,
}: {
  request: Request
  branchId: string
  run: Run
  pending: boolean
  success: () => void
}) {
  const { t } = useTranslation()
  const form = useValidatedForm(registration, {
    full_name: '',
    phone: '',
    phoneCountry: defaultPhoneCountry,
    date_of_birth: '',
  })
  const { errors } = form.formState
  return (
    <form
      className="grid gap-3"
      noValidate
      onSubmit={form.handleSubmit(({ phoneCountry: country, ...data }) =>
        run(async () => {
          try {
            await request('/my/customers', {
              method: 'POST',
              data: {
                ...data,
                phone: normalizeCustomerPhone(data.phone, country) ?? data.phone,
                date_of_birth: data.date_of_birth || undefined,
                registration_branch_id: branchId,
              },
            })
          } catch (failure) {
            if (
              !mapFieldErrors(
                normalizeApiError(failure),
                ['full_name', 'phone', 'date_of_birth'],
                form.setError,
              )
            )
              throw failure
            return
          }
          success()
        }),
      )}
    >
      <TextField
        field={form.register('full_name')}
        required
        label={t('auth.fullName')}
        error={errors.full_name?.message}
      />
      <PhoneCountryField field={form.register('phoneCountry')} />
      <TextField
        field={form.register('phone')}
        required
        type="tel"
        autoComplete="tel"
        description={t('monitor.phoneHelp')}
        dir="ltr"
        label={t('manage.phone')}
        error={errors.phone?.message}
      />
      <TextField
        field={form.register('date_of_birth')}
        type="date"
        dir="ltr"
        label={t('monitor.birthDate')}
        error={errors.date_of_birth?.message}
      />
      <LoadingButton type="submit" pending={pending}>
        {t('owner.action.register')}
      </LoadingButton>
    </form>
  )
}

type LoyaltyAction = {
  customer: Customer
  branchId: string
  run: Run
  pending: boolean
  error?: ApiError
  success: (transaction: Schema['TransactionResponse']) => void
}
const canRestart = (sent: boolean, error?: ApiError) =>
  !sent || (error?.kind === 'http' && [400, 403, 404, 409, 422].includes(error.info.status ?? 0))

function Earn({ customer, branchId, run, pending, error, success }: LoyaltyAction) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const [submitted, setSubmitted] = useState(false)
  const [products, setProducts] = useState<Schema['ProductResponse'][]>([])
  const [preview, setPreview] = useState<{
    result: Schema['PreviewResponse']
    confirm: Schema['EarnInput']
  }>()
  const settings = useQuery<Schema['SettingsResponse'], ApiError>({
    queryKey: [...api.key, 'loyalty-settings'],
    queryFn: ({ signal }) => api.request('/my/loyalty/settings', { signal }),
  })
  const manual = settings.data?.earning_mode === 'MANUAL'
  const quantity = settings.data?.earning_mode === 'QUANTITY_BASED'
  const stamps = settings.data?.program_type === 'STAMPS'
  const itemized = quantity && stamps
  const itemLabel = (product: Schema['ProductResponse']) =>
    api.language === 'ar' ? product.name_ar : product.name_en
  const needsPurchase =
    settings.data !== undefined &&
    (stamps ||
      settings.data.earning_mode === 'PURCHASE_BASED' ||
      amountUnits(settings.data.minimum_purchase_amount) > 0n)
  const validation = z.object({
    purchase_quantity: z
      .string()
      .check(
        z.refine((value) => !quantity || itemized || validRulePoints(value), 'owner.validQuantity'),
      ),
    items: z
      .record(z.string(), z.string())
      .check(
        z.refine(
          (value) => !itemized || products.every(({ id }) => validRulePoints(value[id] ?? '')),
          'owner.validProductQuantities',
        ),
      ),
    manual_points: z
      .string()
      .check(
        z.refine(
          (value) => !manual || (stamps && value === '0') || validRulePoints(value),
          stamps ? 'owner.validStampQuantity' : 'owner.validPoints',
        ),
      ),
    purchase_amount: z.string().check(
      z.refine(
        (value) => {
          if (!value) return !needsPurchase
          return validPurchaseAmount(value) && (!stamps || amountUnits(value) > 0n)
        },
        stamps ? 'owner.validStampPurchaseAmount' : 'owner.validAmount',
      ),
    ),
  })
  const form = useValidatedForm(validation, {
    manual_points: '',
    purchase_amount: '',
    purchase_quantity: '',
    items: {},
  })
  const { errors } = form.formState

  if (preview)
    return (
      <div className="grid gap-2">
        {preview.result.purchase_amount != null && (
          <p>
            {t('owner.transactionPurchase')}{' '}
            <bdi>
              {formatCurrency(
                preview.result.purchase_amount,
                preview.result.currency,
                api.language,
              )}
            </bdi>
          </p>
        )}
        <p>
          {t(
            preview.result.program_type === 'STAMPS' ? 'owner.stampsToEarn' : 'owner.pointsToEarn',
            {
              points: formatInteger(preview.result.calculated_points, api.language),
            },
          )}
        </p>
        <p>
          {t(
            preview.result.program_type === 'STAMPS'
              ? 'owner.stampBalanceAfter'
              : 'owner.balanceAfter',
            {
              points: formatInteger(preview.result.balance_after, api.language),
            },
          )}
        </p>
        <LoadingButton
          pending={pending}
          onClick={() =>
            void run(async () => {
              setSubmitted(true)
              const transaction = await api.request<Schema['TransactionResponse']>(
                '/my/loyalty/transactions',
                {
                  method: 'POST',
                  data: preview.confirm,
                },
              )
              success(transaction)
            })
          }
        >
          {t('owner.confirm')}
        </LoadingButton>
        {canRestart(submitted, error) && (
          <Button
            variant="outline"
            disabled={pending}
            onClick={() => {
              setPreview(undefined)
              setSubmitted(false)
            }}
          >
            {t('owner.back')}
          </Button>
        )}
      </div>
    )
  return (
    <QuerySection query={settings}>
      {({ currency }) => {
        const amountField = (
          <TextField
            label={t('owner.purchaseAmount', { currency })}
            field={form.register('purchase_amount')}
            error={errors.purchase_amount?.message}
            required={needsPurchase}
            inputMode="decimal"
            dir="ltr"
          />
        )
        return (
          <form
            noValidate
            className="grid gap-3"
            onSubmit={form.handleSubmit((values) =>
              run(async () => {
                const data: Schema['PreviewInput'] = {
                  customer_id: customer.id,
                  branch_id: branchId,
                  ...(manual && { manual_points: Number(values.manual_points) }),
                  ...(quantity &&
                    !itemized && { purchase_quantity: Number(values.purchase_quantity) }),
                  ...(itemized && {
                    products: products.map(({ id }) => ({
                      product_id: id,
                      quantity: Number(values.items[id]),
                    })),
                  }),
                  ...(values.purchase_amount && { purchase_amount: values.purchase_amount }),
                }
                try {
                  const result = await api.request<Schema['PreviewResponse']>(
                    '/my/loyalty/earn/preview',
                    {
                      method: 'POST',
                      data,
                    },
                  )
                  setPreview({
                    result,
                    confirm: {
                      ...data,
                      settings_version: result.settings_version,
                      expected_balance_before: String(result.balance_before),
                      idempotency_key: crypto.randomUUID(),
                    },
                  })
                } catch (failure) {
                  const issue = normalizeApiError(failure)
                  if (
                    !mapFieldErrors(
                      issue,
                      ['manual_points', 'purchase_amount', 'purchase_quantity'],
                      form.setError,
                    )
                  )
                    throw issue
                }
              }),
            )}
          >
            {stamps && amountField}
            {manual && (
              <TextField
                label={t(stamps ? 'owner.unit.STAMPS' : 'owner.points')}
                field={form.register('manual_points')}
                error={errors.manual_points?.message}
                required
                inputMode="numeric"
                dir="ltr"
              />
            )}
            {manual && stamps && (
              <p className="text-sm text-muted-foreground">{t('owner.manualZeroStamps')}</p>
            )}
            {itemized && (
              <div className="grid gap-3">
                <p className="text-sm text-muted-foreground">
                  {t('owner.purchaseWithoutStampsHelp')}
                </p>
                <EntityPicker<Schema['ProductResponse']>
                  title={t('owner.searchProducts')}
                  scope={[...api.key, 'loyalty-products', 'earning', branchId]}
                  load={(params, signal) =>
                    api.request('/my/loyalty/products', {
                      params: { ...params, branch_id: branchId, for_earning: true },
                      signal,
                    })
                  }
                  display={itemLabel}
                  selected={products.map(({ id }) => id)}
                  pick={(product) => {
                    if (pending) return
                    if (products.some(({ id }) => id === product.id)) {
                      setProducts(products.filter(({ id }) => id !== product.id))
                      form.unregister(`items.${product.id}`)
                    } else if (products.length < 30) {
                      setProducts([...products, product])
                      form.setValue(`items.${product.id}`, '1')
                    }
                  }}
                />
                {products.map((product) => (
                  <TextField
                    key={product.id}
                    label={t('owner.productQuantity', { name: itemLabel(product) })}
                    field={form.register(`items.${product.id}`)}
                    error={errors.items?.[product.id]?.message}
                    required
                    inputMode="numeric"
                    dir="ltr"
                  />
                ))}
                {typeof errors.items?.message === 'string' && (
                  <p role="alert" className="text-sm text-danger">
                    {t(errors.items.message)}
                  </p>
                )}
              </div>
            )}
            {quantity && !itemized && (
              <TextField
                label={t('owner.purchaseQuantity')}
                field={form.register('purchase_quantity')}
                error={errors.purchase_quantity?.message}
                required
                inputMode="numeric"
                dir="ltr"
              />
            )}
            {!stamps && amountField}
            <LoadingButton type="submit" pending={pending}>
              {t('owner.preview')}
            </LoadingButton>
          </form>
        )
      }}
    </QuerySection>
  )
}

function Redeem({
  customer,
  branchId,
  run,
  pending,
  error,
  success,
  rewardId,
}: LoyaltyAction & { rewardId?: string }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const [page, setPage] = useState(1)
  const [submitted, setSubmitted] = useState(false)
  const [preview, setPreview] = useState<{
    result: Schema['RedemptionPreview']
    confirm: Schema['ConfirmRedemption']
  }>()
  const endpoint = '/my/rewards/redemptions'
  const data = { customer_id: customer.id, branch_id: branchId, page, page_size: 10 }
  const catalog = useQuery<Schema['RedemptionPreview'], ApiError>({
    queryKey: [...api.key, 'reward-preview', branchId, customer.id, page, rewardId],
    enabled: !preview,
    queryFn: ({ signal }) =>
      api.request(`${endpoint}/preview`, {
        method: 'POST',
        data: { ...data, reward_id: rewardId },
        signal,
      }),
  })
  function quote(id: string, amount?: string) {
    return run(async () => {
      const result = await api.request<Schema['RedemptionPreview']>(`${endpoint}/preview`, {
        method: 'POST',
        data: { ...data, reward_id: id, voucher_amount: amount },
      })
      if (!result.selected_reward?.eligible || !result.reward_revision)
        throw new ApiError('unknown', 'owner.rewardUnavailable')
      setPreview({
        result,
        confirm: {
          customer_id: customer.id,
          branch_id: branchId,
          reward_id: id,
          voucher_amount: amount,
          settings_version: result.settings_version,
          reward_revision: result.reward_revision,
          balance_revision: result.balance_revision,
          idempotency_key: crypto.randomUUID(),
        },
      })
    })
  }
  if (preview)
    return (
      <div className="grid gap-2">
        <p>
          {t(
            preview.result.program_type === 'STAMPS'
              ? 'owner.stampBalanceAfter'
              : 'owner.balanceAfter',
            {
              points: formatInteger(preview.result.expected_remaining_balance ?? 0, api.language),
            },
          )}
        </p>
        {preview.result.voucher_amount && preview.result.selected_reward?.currency && (
          <div className="grid gap-1" aria-live="polite">
            <p>
              {t('owner.voucherAmount')}{' '}
              <bdi>
                {formatCurrency(
                  preview.result.voucher_amount,
                  preview.result.selected_reward.currency,
                  api.language,
                )}
              </bdi>
            </p>
            <p>
              {t('owner.voucherPointsCost', {
                points: formatInteger(preview.result.points_to_deduct ?? 0, api.language),
              })}
            </p>
            <p>
              {t('owner.voucherRemaining')}{' '}
              <bdi>
                {formatCurrency(
                  preview.result.remaining_voucher_amount ?? '0',
                  preview.result.selected_reward.currency,
                  api.language,
                )}
              </bdi>
            </p>
          </div>
        )}
        <LoadingButton
          pending={pending}
          onClick={() =>
            void run(async () => {
              setSubmitted(true)
              const transaction = await api.request<Schema['TransactionResponse']>(endpoint, {
                method: 'POST',
                data: preview.confirm,
              })
              success(transaction)
            })
          }
        >
          {t('owner.confirm')}
        </LoadingButton>
        {canRestart(submitted, error) && (
          <Button
            variant="outline"
            disabled={pending}
            onClick={() => {
              setPreview(undefined)
              setSubmitted(false)
            }}
          >
            {t('owner.back')}
          </Button>
        )}
      </div>
    )
  return (
    <QuerySection query={catalog}>
      {({ rewards, redeemable_balance, selected_reward, program_type }) => {
        const offered = rewardId ? (selected_reward ? [selected_reward] : []) : rewards.items
        return (
          <div className="grid gap-2">
            <p>
              {t(program_type === 'STAMPS' ? 'owner.availableStamps' : 'owner.availablePoints', {
                points: formatInteger(redeemable_balance, api.language),
              })}
            </p>
            {!offered.length && <p>{t('owner.noRewards')}</p>}
            {offered.map((reward) =>
              reward.maximum_voucher_amount != null && reward.currency ? (
                <VoucherQuote
                  key={reward.id}
                  reward={reward}
                  pending={pending}
                  onQuote={(amount) => quote(reward.id, amount)}
                />
              ) : (
                <Button
                  key={reward.id}
                  variant="outline"
                  className="h-auto min-h-11 justify-between whitespace-normal"
                  disabled={!reward.eligible || pending}
                  onClick={() => void quote(reward.id)}
                >
                  <bdi>
                    {businessText(
                      { ar: reward.name_ar, en: reward.name_en, legacy: reward.name },
                      api.language,
                    )?.text ?? reward.name}
                  </bdi>
                  <span>
                    {program_type === 'STAMPS'
                      ? t('owner.stampsValue', {
                          points: formatInteger(reward.points_required, api.language),
                        })
                      : formatInteger(reward.points_required, api.language)}
                    {!reward.eligible && (
                      <span className="block text-xs">
                        {t(
                          program_type === 'STAMPS'
                            ? 'owner.insufficientStamps'
                            : 'owner.insufficientRewardBalance',
                        )}
                      </span>
                    )}
                  </span>
                </Button>
              ),
            )}
            {!rewardId && (page > 1 || rewards.total_pages > 1) && (
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  disabled={page === 1 || pending}
                  onClick={() => setPage(page - 1)}
                >
                  {t('owner.previous')}
                </Button>
                <Button
                  variant="outline"
                  disabled={page >= rewards.total_pages || pending}
                  onClick={() => setPage(page + 1)}
                >
                  {t('owner.next')}
                </Button>
              </div>
            )}
          </div>
        )
      }}
    </QuerySection>
  )
}

function VoucherQuote({
  reward,
  pending,
  onQuote,
}: {
  reward: Schema['RewardEligibility']
  pending: boolean
  onQuote: (amount: string) => Promise<void>
}) {
  const { t } = useTranslation()
  const { language } = useOwnerApi()
  const max = reward.maximum_voucher_amount ?? '0'
  const currency = reward.currency ?? ''
  const name =
    businessText({ ar: reward.name_ar, en: reward.name_en, legacy: reward.name }, language)?.text ??
    reward.name
  const schema = z.object({
    amount: z
      .string()
      .check(
        z.refine(
          (value) => /^[1-9][0-9]{0,32}$/.test(value) && BigInt(value) <= BigInt(max),
          'owner.voucherInvalidAmount',
        ),
      ),
  })
  const form = useValidatedForm(schema, { amount: '' })
  return (
    <form
      noValidate
      className="grid min-w-0 gap-2"
      onSubmit={form.handleSubmit(({ amount }) => onQuote(amount))}
    >
      <bdi className="font-semibold">{name}</bdi>
      <VoucherConversion
        points={reward.points_required}
        value={reward.reward_value}
        currency={currency}
        language={language}
      />
      <VoucherValue value={{ amount: max, currency }} language={language} />
      {max === '0' ? (
        <p>{t('owner.voucherTooSmall')}</p>
      ) : (
        <>
          <TextField
            label={t('owner.voucherAmountCurrency', { currency })}
            field={form.register('amount')}
            error={form.formState.errors.amount?.message}
            inputMode="numeric"
            required
            dir="ltr"
          />
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={pending}
              onClick={() => form.setValue('amount', max, { shouldValidate: true })}
            >
              {t('owner.voucherMax')}
            </Button>
            <LoadingButton type="submit" pending={pending}>
              {t('owner.preview')}
            </LoadingButton>
          </div>
        </>
      )}
    </form>
  )
}
