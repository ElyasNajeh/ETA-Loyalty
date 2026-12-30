import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { FormField } from '@/components/shared/form-field'
import { ImageUpload } from '@/components/shared/image-upload'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { validEntityId } from '@/features/auth/contracts'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { useImagePreview } from '@/hooks/use-image-preview'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { hasCoverage, useOwnerApi, useOwnerEntitlement, type Schema } from './api'
import { amountUnits, validPurchaseAmount } from './loyalty-input'
import { RewardCard } from './reward-catalog'
import { rewardImage, rewardName, rewardTypes } from './reward-model'

type Reward = Schema['RewardResponse']
const positivePoints = (value: string) =>
  /^\d{1,19}$/.test(value) && BigInt(value) > 0n && BigInt(value) <= 9223372036854775807n
const needsValue = (kind?: string) => kind !== 'FREE_ITEM' && kind !== 'CUSTOM'
const name = z.string().check(z.trim(), z.maxLength(200, 'owner.rewardNameLimit'))
const draftFields = z.object({
  name_ar: name,
  name_en: name,
  description_ar: z.string().check(z.trim(), z.maxLength(4000, 'owner.rewardDescriptionLimit')),
  description_en: z.string().check(z.trim(), z.maxLength(4000, 'owner.rewardDescriptionLimit')),
  points_required: z.string().check(z.refine(positivePoints, 'owner.rewardCostInvalid')),
  reward_type: z.enum(rewardTypes),
  reward_value: z.string(),
  is_active: z.boolean(),
})

function rewardSchema(existing?: Reward) {
  return draftFields.check(
    z.superRefine((draft, context) => {
      const legacyName =
        existing &&
        !existing.name_ar &&
        !existing.name_en &&
        !draft.name_ar &&
        draft.name_en === existing.name
      if (!legacyName) {
        for (const key of ['name_ar', 'name_en'] as const) {
          if (!draft[key])
            context.addIssue({ code: 'custom', message: 'owner.rewardNameRequired', path: [key] })
        }
      }
      const legacyDescription =
        existing &&
        !existing.description_ar &&
        !existing.description_en &&
        !draft.description_ar &&
        draft.description_en === existing.description
      if (!legacyDescription && Boolean(draft.description_ar) !== Boolean(draft.description_en)) {
        context.addIssue({
          code: 'custom',
          message: 'owner.rewardDescriptionPair',
          path: [draft.description_ar ? 'description_en' : 'description_ar'],
        })
      }
      if (
        needsValue(draft.reward_type) &&
        (!validPurchaseAmount(draft.reward_value) ||
          amountUnits(draft.reward_value) === 0n ||
          (draft.reward_type === 'PERCENTAGE_DISCOUNT' &&
            amountUnits(draft.reward_value) > 1_000_000n))
      )
        context.addIssue({
          code: 'custom',
          message: 'owner.rewardValueInvalid',
          path: ['reward_value'],
        })
    }),
  )
}
type Draft = z.input<typeof draftFields>
const fields = [
  'name_ar',
  'name_en',
  'description_ar',
  'description_en',
  'points_required',
  'reward_value',
  'reward_type',
] as const

function toDraft(reward?: Reward): Draft {
  return {
    name_ar: reward?.name_ar ?? '',
    name_en: reward?.name_en ?? reward?.name ?? '',
    description_ar: reward?.description_ar ?? '',
    description_en: reward?.description_en ?? reward?.description ?? '',
    points_required: reward ? String(reward.points_required) : '',
    reward_type: reward?.reward_type ?? 'FREE_ITEM',
    reward_value: reward?.reward_value ?? '',
    is_active: reward?.is_active ?? true,
  }
}

export function Component() {
  const { t } = useTranslation()
  const { rewardId } = useParams()
  const api = useOwnerApi()
  const entitlement = useOwnerEntitlement()
  const detail = useQuery<Reward, ApiError>({
    queryKey: [...api.key, 'rewards', 'detail', rewardId],
    enabled: validEntityId(rewardId),
    queryFn: ({ signal }) => api.request(`/my/rewards/${rewardId}`, { signal }),
  })
  if (rewardId && !validEntityId(rewardId)) return <p role="alert">{t('feedback.notFoundTitle')}</p>
  return (
    <QuerySection query={entitlement}>
      {(coverage) =>
        rewardId ? (
          <QuerySection query={detail}>
            {(reward) => (
              <Editor key={reward.id} existing={reward} readOnly={!hasCoverage(coverage.status)} />
            )}
          </QuerySection>
        ) : (
          <Editor readOnly={!hasCoverage(coverage.status)} />
        )
      }
    </QuerySection>
  )
}

function Editor({ existing, readOnly }: { existing?: Reward; readOnly: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const navigate = useNavigate()
  const { search } = useLocation()
  const returnTo = { pathname: '/merchant/rewards', search }
  const form = useValidatedForm(rewardSchema(existing), toDraft(existing))
  const value = useWatch({ control: form.control })
  const { errors, dirtyFields, isDirty, isSubmitting } = form.formState
  const [replacement, setReplacement] = useState<{ draft: Draft; previous: Reward }>()
  const [persisted, setPersisted] = useState(existing)
  const [file, setFile] = useState<File | null>(null)
  const [remove, setRemove] = useState(false)
  const [error, setError] = useState<ApiError>()
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    if (saved) void navigate({ pathname: '/merchant/rewards', search }, { replace: true })
  }, [saved, navigate, search])
  const [creationUncertain, setCreationUncertain] = useState(false)
  const image = useImagePreview(file)
  const typeId = useId()
  const lock = useSubmissionLock()
  const changed = isDirty || Boolean(file) || remove || (!persisted && !readOnly)

  async function save(draft: Draft, previousId?: string) {
    if (readOnly || creationUncertain) return
    await lock(async () => {
      setError(undefined)
      let reward = persisted
      try {
        if (isDirty || !reward) {
          const data: Schema['RewardCreate'] = {
            ...draft,
            description_ar: draft.description_ar || null,
            description_en: draft.description_en || null,
            reward_value: needsValue(draft.reward_type) ? draft.reward_value : null,
          }
          const patch: Schema['RewardPatch'] = {
            ...(dirtyFields.name_ar || dirtyFields.name_en
              ? { name_ar: data.name_ar, name_en: data.name_en }
              : {}),
            ...(dirtyFields.description_ar || dirtyFields.description_en
              ? { description_ar: data.description_ar, description_en: data.description_en }
              : {}),
            ...(dirtyFields.points_required && { points_required: data.points_required }),
            ...(dirtyFields.reward_type && { reward_type: data.reward_type }),
            ...(dirtyFields.reward_type || dirtyFields.reward_value
              ? { reward_value: data.reward_value }
              : {}),
            ...(dirtyFields.is_active && { is_active: data.is_active }),
          }
          reward = await api.request<Reward>(reward ? `/my/rewards/${reward.id}` : '/my/rewards', {
            method: reward ? 'PATCH' : 'POST',
            data: { ...(reward ? patch : data), replace_active_reward_id: previousId },
          })
          setPersisted(reward)
          form.reset(toDraft(reward))
          void cache.invalidateQueries({ queryKey: [...api.key, 'rewards'] })
          void cache.invalidateQueries({ queryKey: [...api.key, 'analytics'] })
          void cache.invalidateQueries({ queryKey: [...api.key, 'reward-preview'] })
          void cache.invalidateQueries({ queryKey: [...api.key, 'customers'] })
        }
        if (file) {
          const data = new FormData()
          data.append('file', file)
          await api.request(`/my/rewards/${reward.id}/image`, { method: 'PUT', data })
        } else if (remove) {
          await api.request(`/my/rewards/${reward.id}/image`, { method: 'DELETE' })
        }
        setFile(null)
        setRemove(false)
        void cache.invalidateQueries({ queryKey: [...api.key, 'rewards'] })
        toast.success(t('owner.rewardSaved'))
      } catch (cause) {
        const issue = normalizeApiError(cause)
        if (issue.kind === 'cancelled') return
        if (!reward && (issue.kind !== 'http' || (issue.info.status ?? 0) >= 500))
          setCreationUncertain(true)
        if (issue.info.code === 'ACTIVE_REWARD_CONFLICT') {
          try {
            const active = await api.request<Reward | null>('/my/rewards/active')
            const previous = active?.id !== reward?.id ? active : undefined
            if (previous) {
              setReplacement({ draft, previous })
              return
            }
          } catch (fetchError) {
            setError(normalizeApiError(fetchError))
            return
          }
        }
        if (!mapFieldErrors(issue, fields, form.setError)) setError(issue)
        return
      }
      setSaved(true)
    })
  }

  return (
    <div className="grid min-w-0 gap-4">
      <Link className="justify-self-start text-link underline" to={returnTo}>
        {t('workspace.ownerRewards')}
      </Link>
      <h1 className="text-2xl font-bold">
        {t(existing ? 'owner.rewardEdit' : 'owner.rewardCreate')}
      </h1>
      {replacement && (
        <ConfirmDialog
          open
          title={t('owner.replaceReward')}
          description={t('owner.replaceRewardHelp', {
            name: rewardName(replacement.previous, api.language),
          })}
          confirmLabel={t('owner.replaceReward')}
          onCancel={() => setReplacement(undefined)}
          onConfirm={() => {
            setReplacement(undefined)
            void save(replacement.draft, replacement.previous.id)
          }}
        />
      )}
      {readOnly && <p role="status">{t('owner.readOnly')}</p>}
      <UnsavedChanges
        dirty={!saved && (isDirty || Boolean(file) || remove || isSubmitting)}
        pending={isSubmitting}
        watchSearch
      />
      <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <form
          noValidate
          className="workspace-panel grid min-w-0 gap-4"
          onSubmit={form.handleSubmit((draft) => save(draft))}
        >
          <fieldset
            className="grid min-w-0 gap-4 sm:grid-cols-2"
            disabled={readOnly || isSubmitting}
          >
            {(
              ['name_ar', 'name_en', 'description_ar', 'description_en', 'points_required'] as const
            ).map((field) => (
              <TextField
                key={field}
                label={t(
                  field === 'points_required' &&
                    (existing?.program_type ?? api.programType) === 'STAMPS'
                    ? 'owner.rewardStampCost'
                    : `owner.rewardField.${field}`,
                )}
                field={form.register(field)}
                required={
                  field === 'points_required' ||
                  (!field.startsWith('description') &&
                    (!existing ||
                      Boolean(existing.name_ar) ||
                      Boolean(dirtyFields.name_ar || dirtyFields.name_en)))
                }
                multiline={field.startsWith('description')}
                inputMode={field === 'points_required' ? 'numeric' : undefined}
                error={errors[field]?.message}
              />
            ))}
            <FormField
              id={typeId}
              label={t('owner.rewardType')}
              required
              error={errors.reward_type?.message}
            >
              <select className="auth-input" id={typeId} required {...form.register('reward_type')}>
                {rewardTypes.map((kind) => (
                  <option key={kind} value={kind}>
                    {t(`owner.rewardTypes.${kind}`)}
                  </option>
                ))}
              </select>
            </FormField>
            {needsValue(value.reward_type) && (
              <TextField
                label={t('owner.rewardField.reward_value')}
                field={form.register('reward_value')}
                required
                inputMode="decimal"
                dir="ltr"
                error={errors.reward_value?.message}
              />
            )}
            <label className="flex min-h-11 items-center gap-2">
              <input type="checkbox" {...form.register('is_active')} />
              {t('owner.rewardAvailable')}
            </label>
            <div className="min-w-0 sm:col-span-2">
              <ImageUpload
                label={t('owner.rewardImage')}
                value={file}
                onChange={setFile}
                disabled={readOnly || isSubmitting}
              />
              {persisted?.image_path && (
                <label className="flex min-h-11 items-center gap-2">
                  <input
                    type="checkbox"
                    checked={remove}
                    disabled={Boolean(file)}
                    onChange={(event) => setRemove(event.target.checked)}
                  />
                  {t('owner.removeRewardImage')}
                </label>
              )}
            </div>
          </fieldset>
          <FormFailure error={error} />
          {creationUncertain && <p role="alert">{t('owner.rewardCreateUncertain')}</p>}
          <div className="flex flex-wrap gap-2">
            <LoadingButton
              type="submit"
              pending={isSubmitting}
              disabled={readOnly || !changed || creationUncertain}
            >
              {t('owner.saveLoyalty')}
            </LoadingButton>
            <Button asChild variant="outline">
              <Link to={returnTo}>{t('actions.cancel')}</Link>
            </Button>
          </div>
        </form>
        <section className="workspace-panel grid min-w-0 gap-3">
          <h2 className="font-semibold">{t('owner.designPreview')}</h2>
          <RewardCard
            name={
              (api.language === 'ar' ? value.name_ar : value.name_en) ||
              value.name_en ||
              value.name_ar ||
              ''
            }
            description={api.language === 'ar' ? value.description_ar : value.description_en}
            points={
              value.points_required && positivePoints(value.points_required)
                ? value.points_required
                : undefined
            }
            unit={existing?.program_type ?? api.programType}
            image={file ? image?.url : !remove && persisted ? rewardImage(persisted) : undefined}
            language={api.language}
            status={<span>{t(value.is_active ? 'owner.enabled' : 'owner.disabled')}</span>}
          />
        </section>
      </div>
    </div>
  )
}
