import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { EntityPicker } from '@/components/shared/entity-picker'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { useOwnerApi, useOwnerBranch, type Schema } from './api'

const name = z
  .string()
  .check(z.trim(), z.minLength(1, 'validation.required'), z.maxLength(120, 'validation.invalid'))
const schema = z.object({
  name_ar: name,
  name_en: name,
  limited: z.boolean(),
  is_active: z.boolean(),
})
type Product = Schema['ProductResponse']

export function EligibleProducts({ readOnly }: { readOnly: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const { branchId } = useOwnerBranch()
  const cache = useQueryClient()
  const [selection, setSelection] = useState<Product>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  const form = useValidatedForm(schema, {
    name_ar: '',
    name_en: '',
    limited: false,
    is_active: true,
  })
  const { errors, isDirty } = form.formState

  function pick(product?: Product) {
    setSelection(product)
    form.reset({
      name_ar: product?.name_ar ?? '',
      name_en: product?.name_en ?? '',
      limited: Boolean(product?.branch_id),
      is_active: product?.is_active ?? true,
    })
  }

  return (
    <section className="workspace-panel grid min-w-0 gap-3">
      <h2 className="text-lg font-semibold">{t('owner.eligibleProducts')}</h2>
      <p className="text-sm text-muted-foreground">{t('owner.eligibleProductsHelp')}</p>
      <EntityPicker<Product>
        title={t('owner.searchProducts')}
        scope={[...api.key, 'loyalty-products', branchId]}
        load={(params, signal) =>
          api.request('/my/loyalty/products', {
            params: { ...params, branch_id: branchId },
            signal,
          })
        }
        display={(product) => (api.language === 'ar' ? product.name_ar : product.name_en)}
        selected={selection ? [selection.id] : []}
        pick={(product) => {
          if (!isDirty && !pending) pick(product)
        }}
      />
      {!readOnly && (
        <form
          className="grid gap-3"
          noValidate
          onSubmit={form.handleSubmit((draft) =>
            lock(async () => {
              setPending(true)
              setError(undefined)
              try {
                const endpoint = selection
                  ? `/my/loyalty/products/${selection.id}`
                  : '/my/loyalty/products'
                const updated = await api.request<Product>(endpoint, {
                  method: selection ? 'PUT' : 'POST',
                  data: {
                    name_ar: draft.name_ar,
                    name_en: draft.name_en,
                    is_active: draft.is_active,
                    branch_id: draft.limited ? (selection?.branch_id ?? branchId) : null,
                  },
                })
                pick(updated)
                void cache.invalidateQueries({ queryKey: [...api.key, 'loyalty-products'] })
                void cache.invalidateQueries({ queryKey: [...api.key, 'loyalty-settings'] })
                toast.success(t('owner.productSaved'))
              } catch (cause) {
                const issue = normalizeApiError(cause)
                if (
                  issue.kind !== 'cancelled' &&
                  !mapFieldErrors(issue, ['name_ar', 'name_en', 'is_active'], form.setError)
                )
                  setError(issue)
              } finally {
                setPending(false)
              }
            }),
          )}
        >
          <UnsavedChanges dirty={isDirty} pending={pending} watchSearch />
          <fieldset className="grid min-w-0 gap-3" disabled={pending}>
            <legend className="font-semibold">
              {t(selection ? 'owner.editProduct' : 'owner.addProduct')}
            </legend>
            <div className="grid gap-3 sm:grid-cols-2">
              <TextField
                label={t('owner.productNameAr')}
                field={form.register('name_ar')}
                error={errors.name_ar?.message}
                required
              />
              <TextField
                label={t('owner.productNameEn')}
                field={form.register('name_en')}
                error={errors.name_en?.message}
                required
                dir="ltr"
              />
            </div>
            {(branchId || selection?.branch_id) && (
              <label className="flex min-h-11 items-center gap-2">
                <input type="checkbox" {...form.register('limited')} />
                {t('owner.limitProductBranch')}
              </label>
            )}
            <label className="flex min-h-11 items-center gap-2">
              <input type="checkbox" {...form.register('is_active')} />
              {t('owner.productActive')}
            </label>
          </fieldset>
          <FormFailure error={error} />
          <div className="flex flex-wrap gap-2">
            <LoadingButton type="submit" pending={pending} disabled={!isDirty}>
              {t('owner.saveProduct')}
            </LoadingButton>
            {(selection || isDirty) && (
              <Button variant="outline" disabled={pending} onClick={() => pick()}>
                {t(isDirty ? 'actions.cancel' : 'owner.addProduct')}
              </Button>
            )}
          </div>
        </form>
      )}
    </section>
  )
}
