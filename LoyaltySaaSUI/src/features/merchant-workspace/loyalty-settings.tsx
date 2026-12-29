import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { FormField } from '@/components/shared/form-field'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { FormFailure } from '@/features/auth/form-controls'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { formatCurrency, formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import {
  branchOperational,
  hasCoverage,
  useBranchSubscription,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from './api'
import { EligibleProducts } from './eligible-products'
import { amountUnits, validPurchaseAmount, validRulePoints } from './loyalty-input'
import { useMerchantsApi } from '@/features/merchants/api'
import { CoverageStatus, InvalidBranch } from './presentation'
import { WorkspaceTabs } from './workspace-tabs'

const tabs = ['general', 'earning', 'redemption', 'branch', 'crossBranch'] as const
const modes = ['PURCHASE_BASED', 'VISIT_BASED', 'QUANTITY_BASED', 'MANUAL'] as const
const roundings = ['FLOOR', 'ROUND', 'CEIL'] as const
const settingsSchema = z
  .object({
    currency: z
      .string()
      .check(z.refine((value) => /^[A-Z]{3}$/.test(value), 'owner.validCurrency')),
    earning_mode: z.enum(modes),
    purchase_amount_per_rule: z.string(),
    points_per_rule: z.string(),
    rounding_mode: z.enum(roundings),
    minimum_purchase_amount: z.string().check(z.refine(validPurchaseAmount, 'owner.validAmount')),
    maximum_points_per_transaction: z
      .string()
      .check(z.refine((value) => !value || validRulePoints(value), 'owner.validPoints')),
    allow_cross_branch_redemption: z.boolean(),
  })
  .check(
    z.superRefine((draft, context) => {
      if (
        draft.earning_mode === 'PURCHASE_BASED' &&
        (!validPurchaseAmount(draft.purchase_amount_per_rule) ||
          amountUnits(draft.purchase_amount_per_rule) === 0n)
      ) {
        context.addIssue({
          code: 'custom',
          message: 'owner.validAmount',
          path: ['purchase_amount_per_rule'],
        })
      }
      if (draft.earning_mode !== 'MANUAL' && !validRulePoints(draft.points_per_rule)) {
        context.addIssue({
          code: 'custom',
          message: 'owner.validPoints',
          path: ['points_per_rule'],
        })
      }
    }),
  )
type Draft = z.input<typeof settingsSchema>
type Tab = (typeof tabs)[number]
const earningFields = [
  'purchase_amount_per_rule',
  'points_per_rule',
  'minimum_purchase_amount',
  'maximum_points_per_transaction',
] as const
const keys = [
  'currency',
  'earning_mode',
  'rounding_mode',
  ...earningFields,
  'allow_cross_branch_redemption',
] as const

function toDraft(settings: Schema['SettingsResponse']): Draft {
  return {
    currency: settings.currency,
    earning_mode: settings.earning_mode,
    rounding_mode: settings.rounding_mode,
    purchase_amount_per_rule: settings.purchase_amount_per_rule,
    points_per_rule: String(settings.points_per_rule),
    minimum_purchase_amount: settings.minimum_purchase_amount,
    maximum_points_per_transaction: String(settings.maximum_points_per_transaction ?? ''),
    allow_cross_branch_redemption: settings.allow_cross_branch_redemption,
  }
}

export function Component() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const entitlement = useOwnerEntitlement()
  const settingsKey = [...api.key, 'loyalty-settings'] as const
  const query = useQuery<Schema['SettingsResponse'], ApiError>({
    queryKey: settingsKey,
    enabled: !branch.invalid,
    queryFn: ({ signal }) => api.request('/my/loyalty/settings', { signal }),
  })
  if (branch.invalid) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerLoyalty')}</h1>
      <QuerySection query={query}>
        {(settings) => (
          <WorkspaceTabs
            items={tabs}
            initial="general"
            label="workspace.ownerLoyalty"
            tabLabel={(tab) => t(`owner.loyaltyTab.${tab}`)}
          >
            {(tab) =>
              tab === 'branch' ? (
                <BranchPolicy />
              ) : tab === 'redemption' ? (
                <section className="workspace-panel grid gap-2">
                  <h2 className="text-lg font-semibold">{t('owner.loyaltyTab.redemption')}</h2>
                  <p>{t('owner.redemptionExplanation')}</p>
                </section>
              ) : (
                <QuerySection query={entitlement}>
                  {(coverage) => (
                    <>
                      <SettingsForm
                        key={`${tab}/${branch.branchId ?? ''}/${settings.program_type ?? 'POINTS'}`}
                        tab={tab}
                        settings={settings}
                        readOnly={!hasCoverage(coverage.status)}
                      />
                      {tab === 'earning' && settings.program_type === 'STAMPS' && (
                        <EligibleProducts
                          key={branch.branchId}
                          readOnly={!hasCoverage(coverage.status)}
                        />
                      )}
                    </>
                  )}
                </QuerySection>
              )
            }
          </WorkspaceTabs>
        )}
      </QuerySection>
    </div>
  )
}

function BranchPolicy() {
  const { t } = useTranslation()
  const { branchId } = useOwnerBranch()
  const coverage = useBranchSubscription(branchId)
  return (
    <section className="workspace-panel grid gap-2">
      <h2 className="text-lg font-semibold">{t('owner.loyaltyTab.branch')}</h2>
      <p>{t('owner.branchPolicy')}</p>
      {branchId ? (
        <QuerySection query={coverage}>
          {(branch) =>
            branch ? (
              <>
                <CoverageStatus branch={branch} />
                {!branchOperational(branch) && <p>{t('owner.branchOperationsUnavailable')}</p>}
              </>
            ) : (
              <InvalidBranch />
            )
          }
        </QuerySection>
      ) : (
        <p>{t('owner.chooseBranchForActions')}</p>
      )}
    </section>
  )
}

function SettingsForm({
  tab,
  settings,
  readOnly,
}: {
  tab: Exclude<Tab, 'redemption' | 'branch'>
  settings: Schema['SettingsResponse']
  readOnly: boolean
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const form = useValidatedForm(settingsSchema, toDraft(settings))
  const values = useWatch({ control: form.control })
  const { errors, dirtyFields, isDirty, isValid } = form.formState
  const [problem, setProblem] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const [switching, setSwitching] = useState(false)
  const { branding } = useMerchantsApi()
  const [crossBranch, setCrossBranch] = useState<boolean>()
  const [earningChange, setEarningChange] =
    useState<Schema['app__features__loyalty__schema__SettingsPatch']>()
  const lock = useSubmissionLock()
  const modeId = useId()
  const roundingId = useId()
  const purchase = values.earning_mode === 'PURCHASE_BASED'
  const manual = values.earning_mode === 'MANUAL'
  const unit = settings.program_type ?? 'POINTS'
  const nextUnit = unit === 'POINTS' ? 'STAMPS' : 'POINTS'

  async function switchProgram() {
    await lock(async () => {
      setPending(true)
      setProblem(undefined)
      try {
        const updated = await api.request<Schema['SettingsResponse']>(
          '/my/loyalty/settings/program',
          {
            method: 'POST',
            data: { program_type: nextUnit, expected_version: settings.version },
          },
        )
        cache.setQueryData([...api.key, 'loyalty-settings'], updated)
        cache.setQueryData<Schema['OwnerWorkspaceMerchant']>(branding, (previous) =>
          previous && updated.program_type
            ? { ...previous, program_type: updated.program_type }
            : previous,
        )
        for (const resource of [
          'rewards',
          'reward-preview',
          'transactions',
          'analytics',
          'dashboard',
          'customers',
          'card-design',
          'wallet',
        ]) {
          void cache.invalidateQueries({ queryKey: [...api.key, resource] })
        }
        form.reset(toDraft(updated))
        toast.success(t('owner.loyaltySaved'))
      } catch (cause) {
        const issue = normalizeApiError(cause)
        if (issue.kind !== 'cancelled') setProblem(issue)
      } finally {
        setPending(false)
      }
    })
  }

  async function save(patch: Schema['app__features__loyalty__schema__SettingsPatch']) {
    await lock(async () => {
      setPending(true)
      setProblem(undefined)
      try {
        const updated = await api.request<Schema['SettingsResponse']>('/my/loyalty/settings', {
          method: 'PATCH',
          data: patch,
        })
        cache.setQueryData([...api.key, 'loyalty-settings'], updated)
        form.reset(toDraft(updated))
        toast.success(t('owner.loyaltySaved'))
      } catch (cause) {
        const issue = normalizeApiError(cause)
        if (issue.kind !== 'cancelled' && !mapFieldErrors(issue, keys, form.setError))
          setProblem(issue)
      } finally {
        setPending(false)
      }
    })
  }

  function submit(draft: Draft) {
    if (!isDirty || readOnly) return
    if (tab === 'crossBranch') {
      setCrossBranch(draft.allow_cross_branch_redemption)
    } else if (tab === 'general') {
      return save({ currency: draft.currency })
    } else {
      const patch = {
        ...(dirtyFields.earning_mode && { earning_mode: draft.earning_mode }),
        ...(draft.earning_mode === 'PURCHASE_BASED' &&
          dirtyFields.rounding_mode && { rounding_mode: draft.rounding_mode }),
        ...(draft.earning_mode === 'PURCHASE_BASED' &&
          dirtyFields.purchase_amount_per_rule && {
            purchase_amount_per_rule: draft.purchase_amount_per_rule,
          }),
        ...(draft.earning_mode !== 'MANUAL' &&
          dirtyFields.points_per_rule && { points_per_rule: Number(draft.points_per_rule) }),
        ...(dirtyFields.minimum_purchase_amount && {
          minimum_purchase_amount: draft.minimum_purchase_amount,
        }),
        ...(dirtyFields.maximum_points_per_transaction && {
          maximum_points_per_transaction: draft.maximum_points_per_transaction
            ? Number(draft.maximum_points_per_transaction)
            : null,
        }),
      }
      if (dirtyFields.earning_mode) setEarningChange(patch)
      else return save(patch)
    }
  }

  return (
    <section className="workspace-panel grid gap-4">
      <h2 className="text-lg font-semibold">{t(`owner.loyaltyTab.${tab}`)}</h2>
      {readOnly && <p role="status">{t('owner.readOnly')}</p>}
      {tab === 'general' && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border p-3">
          <p>{t('owner.activeUnit', { unit: t(`owner.unit.${unit}`) })}</p>
          <Button
            variant="outline"
            disabled={readOnly || isDirty || pending}
            onClick={() => setSwitching(true)}
          >
            {t('owner.switchUnit', { unit: t(`owner.unit.${nextUnit}`) })}
          </Button>
        </div>
      )}
      <UnsavedChanges dirty={isDirty} pending={pending} watchSearch />
      <form className="grid gap-3" noValidate onSubmit={form.handleSubmit(submit)}>
        <fieldset disabled={readOnly || pending} className="grid min-w-0 gap-4">
          {tab === 'general' && (
            <TextField
              label={t('owner.rule.currency')}
              field={form.register('currency', {
                setValueAs: (value: string) => value.trim().toUpperCase(),
              })}
              error={errors.currency?.message}
              required
              dir="ltr"
            />
          )}
          {tab === 'earning' && (
            <div className="grid gap-3 sm:grid-cols-2">
              <FormField
                id={modeId}
                label={t('owner.rule.earning_mode')}
                required
                error={errors.earning_mode?.message}
              >
                <select
                  id={modeId}
                  required
                  className="auth-input"
                  {...form.register('earning_mode')}
                >
                  {modes.map((mode) => (
                    <option key={mode} value={mode}>
                      {t(`owner.mode.${mode}`)}
                    </option>
                  ))}
                </select>
              </FormField>
              {purchase && (
                <FormField
                  id={roundingId}
                  label={t('owner.rule.rounding_mode')}
                  required
                  error={errors.rounding_mode?.message}
                >
                  <select
                    id={roundingId}
                    required
                    className="auth-input"
                    {...form.register('rounding_mode')}
                  >
                    {roundings.map((rounding) => (
                      <option key={rounding} value={rounding}>
                        {t(`owner.rounding.${rounding}`)}
                      </option>
                    ))}
                  </select>
                </FormField>
              )}
              {earningFields
                .filter(
                  (name) =>
                    (name !== 'purchase_amount_per_rule' || purchase) &&
                    (name !== 'points_per_rule' || !manual),
                )
                .map((name) => (
                  <TextField
                    key={name}
                    label={t(
                      unit === 'STAMPS' && name === 'points_per_rule'
                        ? 'owner.stampsPerRule'
                        : unit === 'STAMPS' && name === 'maximum_points_per_transaction'
                          ? 'owner.maximumStamps'
                          : `owner.rule.${name}`,
                    )}
                    field={form.register(name)}
                    error={errors[name]?.message}
                    required={name !== 'maximum_points_per_transaction'}
                    inputMode="decimal"
                    dir="ltr"
                  />
                ))}
              <EarningExample values={values} language={api.language} unit={unit} />
            </div>
          )}
          {tab === 'crossBranch' && (
            <>
              <p>
                {t(
                  values.allow_cross_branch_redemption
                    ? 'owner.crossEnabled'
                    : 'owner.crossDisabled',
                )}
              </p>
              <label className="flex items-start gap-2 font-medium">
                <input
                  type="checkbox"
                  className="mt-0.5 size-5"
                  {...form.register('allow_cross_branch_redemption')}
                />
                {t('owner.rule.allow_cross_branch_redemption')}
              </label>
            </>
          )}
        </fieldset>
        <FormFailure error={problem} />
        <LoadingButton
          className="justify-self-start"
          type="submit"
          pending={pending}
          disabled={readOnly || !isDirty || !isValid || pending}
        >
          {t('owner.saveLoyalty')}
        </LoadingButton>
      </form>
      <ConfirmDialog
        open={switching}
        title={t('owner.switchUnit', { unit: t(`owner.unit.${nextUnit}`) })}
        description={t('owner.switchUnitHelp')}
        confirmLabel={t('owner.confirm')}
        onCancel={() => setSwitching(false)}
        onConfirm={() => {
          setSwitching(false)
          void switchProgram()
        }}
      />
      <ConfirmDialog
        open={earningChange !== undefined}
        title={t('owner.rule.earning_mode')}
        description={t('owner.earningChangeHelp')}
        confirmLabel={t('owner.saveLoyalty')}
        onCancel={() => setEarningChange(undefined)}
        onConfirm={() => {
          const patch = earningChange
          setEarningChange(undefined)
          if (patch) void save(patch)
        }}
      />
      <ConfirmDialog
        open={crossBranch !== undefined}
        onCancel={() => setCrossBranch(undefined)}
        title={t('owner.loyaltyTab.crossBranch')}
        description={t(crossBranch ? 'owner.crossEnabled' : 'owner.crossDisabled')}
        confirmLabel={t('owner.saveLoyalty')}
        onConfirm={() => {
          const choice = crossBranch
          setCrossBranch(undefined)
          if (choice !== undefined) void save({ allow_cross_branch_redemption: choice })
        }}
      />
    </section>
  )
}

function EarningExample({
  values,
  language,
  unit,
}: {
  values: Partial<Draft>
  unit: Schema['ProgramType']
  language: ReturnType<typeof useOwnerApi>['language']
}) {
  const { t } = useTranslation()
  const draft = settingsSchema.safeParse(values)
  if (!draft.success) return null
  const data = draft.data
  const purchase = data.earning_mode === 'PURCHASE_BASED'
  const manual = data.earning_mode === 'MANUAL'
  const quantity = data.earning_mode === 'QUANTITY_BASED'
  const amount = purchase ? data.purchase_amount_per_rule : data.minimum_purchase_amount
  const awarded =
    amountUnits(amount) < amountUnits(data.minimum_purchase_amount)
      ? 0
      : Math.min(
          manual ? 10 : Number(data.points_per_rule) * (quantity ? 3 : 1),
          data.maximum_points_per_transaction
            ? Number(data.maximum_points_per_transaction)
            : Infinity,
        )
  return (
    <p className="rounded-md bg-muted px-3 py-2 text-sm sm:col-span-2">
      {t(
        unit === 'STAMPS'
          ? 'owner.stampExample'
          : quantity
            ? 'owner.quantityExample'
            : manual
              ? 'owner.manualExample'
              : purchase
                ? 'owner.purchaseExample'
                : 'owner.visitExample',
        {
          amount: formatCurrency(amount, data.currency, language),
          points: formatInteger(awarded, language),
        },
      )}
    </p>
  )
}
