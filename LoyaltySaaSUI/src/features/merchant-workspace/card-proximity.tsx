import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { FormFailure } from '@/features/auth/form-controls'
import { BranchLocation } from '@/features/merchants/branch-location'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useBranchSubscription, branchOperational, useOwnerApi, type Schema } from './api'

const coordinate = (max: number) =>
  z.string().check(
    z.trim(),
    z.refine(
      (value) =>
        !value || (/^-?\d{1,3}(?:\.\d{1,7})?$/.test(value) && Math.abs(Number(value)) <= max),
      'owner.proximityCoordinates',
    ),
  )
const message = z.string().check(z.trim(), z.maxLength(1000, 'validation.invalid'))
const schema = z
  .object({
    apple_proximity_enabled: z.boolean(),
    google_proximity_enabled: z.boolean(),
    latitude: coordinate(90),
    longitude: coordinate(180),
    proximity_message_ar: message,
    proximity_message_en: message,
  })
  .check(
    z.superRefine((draft, ctx) => {
      if (
        Boolean(draft.latitude) !== Boolean(draft.longitude) ||
        ((draft.apple_proximity_enabled || draft.google_proximity_enabled) && !draft.latitude)
      )
        ctx.addIssue({
          code: 'custom',
          path: [draft.latitude ? 'longitude' : 'latitude'],
          message: 'owner.proximityCoordinates',
        })
      if (Boolean(draft.proximity_message_ar) !== Boolean(draft.proximity_message_en))
        ctx.addIssue({
          code: 'custom',
          path: [draft.proximity_message_ar ? 'proximity_message_en' : 'proximity_message_ar'],
          message: 'owner.proximityMessagePair',
        })
    }),
  )

function values(branch: Schema['BranchResponse']) {
  return {
    apple_proximity_enabled: branch.apple_proximity_enabled ?? branch.proximity_enabled,
    google_proximity_enabled: branch.google_proximity_enabled ?? branch.proximity_enabled,
    latitude: String(branch.latitude ?? ''),
    longitude: String(branch.longitude ?? ''),
    proximity_message_ar: branch.proximity_message_ar ?? '',
    proximity_message_en: branch.proximity_message_en ?? '',
  }
}

export default function CardProximity({ branchId }: { branchId: string }) {
  const api = useOwnerApi()
  const coverage = useBranchSubscription(branchId)
  const query = useQuery<Schema['BranchResponse'], ApiError>({
    queryKey: [...api.key, 'branches', 'detail', branchId],
    queryFn: ({ signal }) => api.request(`/my/branches/${branchId}`, { signal }),
  })
  return (
    <QuerySection query={query}>
      {(branch) => (
        <ProximityForm
          branch={branch}
          editable={Boolean(coverage.data && branchOperational(coverage.data))}
        />
      )}
    </QuerySection>
  )
}

function ProximityForm({
  branch,
  editable,
}: {
  branch: Schema['BranchResponse']
  editable: boolean
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const form = useValidatedForm(schema, values(branch))
  const lock = useSubmissionLock()
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState<ApiError>()
  const { errors, isDirty } = form.formState
  return (
    <section className="workspace-panel grid min-w-0 gap-3">
      <h2 className="text-lg font-semibold">{t('owner.cardTab.proximity')}</h2>
      <p className="text-sm text-muted-foreground">{t('owner.proximityHelp')}</p>
      {!editable && <p role="status">{t('owner.branchOperationsUnavailable')}</p>}
      <UnsavedChanges dirty={isDirty} pending={pending} watchSearch />
      <form
        className="grid min-w-0 gap-3"
        noValidate
        onSubmit={form.handleSubmit((draft) =>
          lock(async () => {
            setPending(true)
            setFailure(undefined)
            try {
              const data: Schema['BranchUpdate'] = {
                ...draft,
                latitude: draft.latitude ? Number(draft.latitude) : null,
                longitude: draft.longitude ? Number(draft.longitude) : null,
                ...(form.formState.dirtyFields.proximity_message_ar ||
                form.formState.dirtyFields.proximity_message_en
                  ? {
                      proximity_message_ar: draft.proximity_message_ar || null,
                      proximity_message_en: draft.proximity_message_en || null,
                    }
                  : { proximity_message_ar: undefined, proximity_message_en: undefined }),
              }
              const saved = await api.request<Schema['BranchResponse']>(
                `/my/branches/${branch.id}`,
                { method: 'PATCH', data },
              )
              cache.setQueryData([...api.key, 'branches', 'detail', branch.id], saved)
              void cache.invalidateQueries({ queryKey: [...api.key, 'wallet'] })
              form.reset(values(saved))
              toast.success(t('owner.proximitySaved'))
            } catch (cause) {
              const issue = normalizeApiError(cause)
              if (
                issue.kind !== 'cancelled' &&
                !mapFieldErrors(
                  issue,
                  ['latitude', 'longitude', 'proximity_message_ar', 'proximity_message_en'],
                  form.setError,
                )
              )
                setFailure(issue)
            } finally {
              setPending(false)
            }
          }),
        )}
      >
        <fieldset disabled={!editable || pending} className="grid min-w-0 gap-3">
          {(['apple_proximity_enabled', 'google_proximity_enabled'] as const).map((name) => (
            <label key={name} className="flex min-h-11 items-center gap-2">
              <input type="checkbox" {...form.register(name)} />
              {t(`owner.${name}`)}
            </label>
          ))}
          <BranchLocation
            bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
            setCoordinate={(key, value) =>
              form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
            }
          />
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            {(['proximity_message_ar', 'proximity_message_en'] as const).map((field) => (
              <TextField
                key={field}
                label={t(`owner.${field}`)}
                field={form.register(field)}
                error={errors[field]?.message}
                multiline
              />
            ))}
          </div>
        </fieldset>
        <FormFailure error={failure} />
        <LoadingButton
          className="justify-self-start"
          type="submit"
          pending={pending}
          disabled={!editable || !isDirty}
        >
          {t('actions.save')}
        </LoadingButton>
      </form>
    </section>
  )
}
