import { useQuery } from '@tanstack/react-query'
import { Languages } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { UseFormRegisterReturn } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { useSession } from '@/features/auth/context'
import { normalizeApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { useMerchantsApi } from './api'

type TranslationInput = components['schemas']['TranslationRequest']
type TranslationResult = components['schemas']['TranslationResult']
type Language = TranslationInput['source']
type Binding = { field: UseFormRegisterReturn; error?: string }
const languages = ['ar', 'en'] as const
const counterpart = (language: Language) => (language === 'ar' ? 'en' : 'ar')
const hasContactDetails =
  /@|https?:\/\/|www\.|(?:\+?\p{Nd}[ ().-]*){6,}|\b(?:password|secret|api[ _-]?key|token)\s*[:=]/iu
const path = '/translation-assistance'

export function TranslationConsent({
  enabled,
  onChange,
}: {
  enabled: boolean
  onChange: (value: boolean) => void
}) {
  const api = useMerchantsApi()
  const { t } = useTranslation()
  const availability = useQuery<components['schemas']['TranslationAvailability']>({
    queryKey: api.translationAvailability,
    queryFn: ({ signal }) => api.request(path, { signal }),
    staleTime: 300_000,
    retry: false,
  })
  if (!availability.data?.enabled) return null
  return (
    <label className="flex min-h-11 items-start gap-2 rounded-lg border border-border p-3 text-sm sm:col-span-2">
      <input
        type="checkbox"
        checked={enabled}
        onChange={(event) => onChange(event.currentTarget.checked)}
        className="mt-1 size-4 shrink-0 accent-primary"
      />
      <span>
        <span className="block font-semibold">{t('manage.translation.enable')}</span>
        {t('manage.translation.privacy')}
      </span>
    </label>
  )
}

export function BilingualFields({
  field,
  labels,
  bind,
  read,
  write,
  enabled,
  required,
  multiline,
}: {
  field: TranslationInput['field']
  labels: Record<Language, string>
  bind: (language: Language) => Binding
  read: (language: Language) => string
  write: (language: Language, value: string) => void
  enabled: boolean
  required: boolean
  multiline: boolean
}) {
  const { t } = useTranslation()
  const session = useSession()
  const request = useRef<AbortController | null>(null)
  const [pending, setPending] = useState<Language>()
  const [error, setError] = useState<string>()
  const [confirmation, setConfirmation] = useState<{
    source: Language
    text: string
    existing: string
  }>()

  useEffect(() => () => request.current?.abort(), [enabled])

  function cancel() {
    request.current?.abort()
    request.current = null
    setPending(undefined)
    setError(undefined)
  }

  async function suggest(source: Language, replace = false, explicit = false) {
    if (!enabled || request.current) return
    const target = counterpart(source)
    const text = read(source).trim()
    const existing = read(target)
    if ((!replace && existing.trim()) || !/\p{L}/u.test(text)) return
    if (
      hasContactDetails.test(text) ||
      /\p{Cc}/u.test(text) ||
      new TextEncoder().encode(text).length > 500
    ) {
      if (explicit) setError('manage.translation.invalid')
      return
    }
    const controller = new AbortController()
    request.current = controller
    setPending(source)
    setError(undefined)
    try {
      const data: TranslationInput = { source, field, text, public_content: true }
      const result = await session.request<TranslationResult>(path, {
        method: 'POST',
        data,
        signal: controller.signal,
      })
      if (!controller.signal.aborted && read(source).trim() === text && read(target) === existing)
        write(target, result.text)
    } catch (failure) {
      const issue = normalizeApiError(failure)
      if (!controller.signal.aborted && issue.kind !== 'cancelled')
        setError(
          issue.info.status === 429 ? 'manage.translation.limit' : 'manage.translation.failed',
        )
    } finally {
      if (request.current === controller) {
        request.current = null
        setPending(undefined)
      }
    }
  }

  return (
    <div className="grid gap-2 sm:col-span-2 sm:grid-cols-2 sm:gap-x-4">
      {languages.map((language) => {
        const { field: binding, error: issue } = bind(language)
        return (
          <div key={language} className="min-w-0">
            <TextField
              label={labels[language]}
              required={required}
              multiline={multiline}
              error={issue}
              field={{
                ...binding,
                onChange(event) {
                  cancel()
                  return binding.onChange(event)
                },
                onBlur(event) {
                  const result = binding.onBlur(event)
                  void suggest(language)
                  return result
                },
              }}
            />
            {enabled && (
              <LoadingButton
                variant="ghost"
                className="-mt-3 px-1.5 text-xs"
                pending={pending === language}
                disabled={Boolean(pending)}
                onClick={() => {
                  const existing = read(counterpart(language))
                  if (existing.trim())
                    setConfirmation({ source: language, text: read(language), existing })
                  else void suggest(language, false, true)
                }}
              >
                <Languages className="size-4" aria-hidden="true" />
                {t(`manage.translation.to.${counterpart(language)}`)}
              </LoadingButton>
            )}
          </div>
        )
      })}
      {enabled && error && (
        <p role="status" className="text-sm text-muted-foreground sm:col-span-2">
          {t(error)}
        </p>
      )}
      {enabled && (
        <ConfirmDialog
          open={Boolean(confirmation)}
          title={t('manage.translation.confirmTitle')}
          description={t('manage.translation.confirmDescription')}
          confirmLabel={t('manage.translation.replace')}
          onCancel={() => setConfirmation(undefined)}
          onConfirm={() => {
            if (
              confirmation &&
              read(confirmation.source) === confirmation.text &&
              read(counterpart(confirmation.source)) === confirmation.existing
            )
              void suggest(confirmation.source, true, true)
            setConfirmation(undefined)
          }}
        />
      )}
    </div>
  )
}
