import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2 } from 'lucide-react'
import { useFieldArray, useWatch } from 'react-hook-form'
import { Button } from '@/components/ui/button'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { FormFailure } from '@/features/auth/form-controls'
import { BranchLocation } from '@/features/merchants/branch-location'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useBranchSubscription, branchOperational, useOwnerApi, type Schema } from './api'

import { proximitySchema, proximityValues, proximityPatch, blankLocation } from './proximity-form'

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
          key={branch.id}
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
  const form = useValidatedForm(proximitySchema, proximityValues(branch))
  const { fields, append, remove } = useFieldArray({
    control: form.control,
    name: 'approach_locations',
  })
  const draft = useWatch({ control: form.control })
  const enabled = draft.apple_proximity_enabled || draft.google_proximity_enabled
  const count = [draft, ...(draft.approach_locations ?? [])].filter(
    (item) => item.latitude?.trim() && item.longitude?.trim(),
  ).length
  const scope = useQuery<Schema['ProximityStatus'], ApiError>({
    queryKey: [...api.key, 'wallet', 'proximity'],
    queryFn: ({ signal }) => api.request('/my/merchant/proximity', { signal }),
  })
  const stored = branch.latitude == null ? 0 : 1 + (branch.approach_locations?.length ?? 0)
  const lock = useSubmissionLock()
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState<ApiError>()
  const { errors, isDirty, dirtyFields } = form.formState
  return (
    <section className="workspace-panel grid min-w-0 gap-3">
      <h2 className="text-lg font-semibold">{t('owner.cardTab.proximity')}</h2>
      <p className="text-sm text-muted-foreground">{t('owner.proximityHelp')}</p>
      <QuerySection query={scope}>
        {({ apple, google }) => (
          <div className="grid gap-1 rounded-lg bg-muted p-3 text-sm">
            <p>{t('owner.appleLimit', { count: apple.eligible_locations })}</p>
            <p>{t('owner.googleLimit', { count: google.eligible_locations })}</p>
            {(apple.eligible_locations +
              (draft.apple_proximity_enabled ? count : 0) -
              (branch.apple_proximity_enabled ? stored : 0) >
              10 ||
              google.eligible_locations +
                (draft.google_proximity_enabled ? count : 0) -
                (branch.google_proximity_enabled ? stored : 0) >
                20) && (
              <p className="font-semibold" role="status">
                {t('owner.locationLimitWarning')}
              </p>
            )}
          </div>
        )}
      </QuerySection>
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
              const data = proximityPatch(
                draft,
                Boolean(dirtyFields.proximity_message_ar || dirtyFields.proximity_message_en),
              )
              const saved = await api.request<Schema['BranchResponse']>(
                `/my/branches/${branch.id}`,
                { method: 'PATCH', data },
              )
              cache.setQueryData([...api.key, 'branches', 'detail', branch.id], saved)
              void cache.invalidateQueries({ queryKey: [...api.key, 'wallet'] })
              form.reset(proximityValues(saved))
              toast.success(t('owner.proximitySaved'))
            } catch (cause) {
              const issue = normalizeApiError(cause)
              if (
                issue.kind !== 'cancelled' &&
                !mapFieldErrors(
                  issue,
                  [
                    'latitude',
                    'longitude',
                    'location_label',
                    'proximity_radius',
                    'proximity_message_ar',
                    'proximity_message_en',
                  ],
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
              <input
                type="checkbox"
                {...form.register(name, {
                  onChange: (event: React.ChangeEvent<HTMLInputElement>) => {
                    if (event.target.checked && !fields.length)
                      append({ ...blankLocation }, { shouldFocus: false })
                  },
                })}
              />
              {t(`owner.${name}`)}
            </label>
          ))}
          <TextField
            label={t('owner.radius')}
            field={form.register('proximity_radius')}
            error={errors.proximity_radius?.message}
            inputMode="numeric"
            dir="ltr"
            required
          />
          <div className="grid min-w-0 gap-3">
            <h3 className="font-semibold" aria-live="polite">
              {t('owner.locationCount', { count })}
            </h3>
            {enabled && !branch.approach_locations?.length && (
              <p className="text-sm text-muted-foreground">{t('owner.secondRequired')}</p>
            )}
            <BranchLocation
              title={t('owner.primaryLocation')}
              required={enabled}
              bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
              setCoordinate={(key, value) =>
                form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
              }
            />
            <TextField
              label={t('owner.pointLabel', { number: 1 })}
              field={form.register('location_label')}
              error={errors.location_label?.message}
            />
            {fields.map((row, index) => {
              const name = `approach_locations.${index}` as const
              const error = errors.approach_locations?.[index]
              return (
                <div key={row.id} className="grid min-w-0 gap-2 border-t border-border pt-3">
                  <BranchLocation
                    key={name}
                    title={t('owner.approachPoint', { number: index + 2 })}
                    required={Boolean(enabled && index === 0) || index > 0}
                    bind={(key) => ({
                      field: form.register(`${name}.${key}`),
                      error: error?.[key]?.message,
                    })}
                    setCoordinate={(key, value) =>
                      form.setValue(`${name}.${key}`, value, {
                        shouldDirty: true,
                        shouldValidate: true,
                      })
                    }
                  />
                  <TextField
                    label={t('owner.pointLabel', { number: index + 2 })}
                    field={form.register(`${name}.label`)}
                    error={error?.label?.message}
                  />
                  {(index > 0 || !enabled) && (
                    <Button
                      type="button"
                      className="justify-self-start"
                      variant="outline"
                      onClick={() => remove(index)}
                    >
                      <Trash2 aria-hidden="true" />
                      {t('owner.removePoint', { number: index + 2 })}
                    </Button>
                  )}
                </div>
              )
            })}
            {!fields.length && errors.approach_locations?.message && (
              <p role="alert" className="text-danger">
                {t('owner.secondRequired')}
              </p>
            )}
            {fields.length < 9 && (
              <Button
                type="button"
                className="justify-self-start"
                variant="outline"
                onClick={() => append({ ...blankLocation })}
              >
                <Plus aria-hidden="true" />
                {t('owner.addPoint')}
              </Button>
            )}
          </div>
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
