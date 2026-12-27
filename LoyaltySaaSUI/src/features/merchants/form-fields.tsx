import { Plus, X } from 'lucide-react'
import { useId, useState, type Ref } from 'react'
import type { UseFormRegisterReturn } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { FormField } from '@/components/shared/form-field'
import { TextField } from '@/components/shared/text-field'
import { Button } from '@/components/ui/button'
import { PasswordInput } from '@/features/auth/form-controls'
import { BilingualFields, TranslationConsent } from './bilingual-fields'
import { BranchLocation } from './branch-location'
import {
  weekdays,
  validInterval,
  type MerchantFields,
  type BranchFields,
  type OwnerFields,
  type HoursDraft,
} from './forms'

type InputBindings<Keys extends string> = (key: Keys) => {
  field: UseFormRegisterReturn
  error?: string
}
type TextBindings<Keys extends string> = {
  bind: InputBindings<Keys>
  read: (key: Keys) => string
  write: (key: Keys, value: string) => void
  legacy?: boolean
}

export function MerchantInputs({
  bind,
  read,
  write,
  legacy = false,
  regenerateSlug,
  showSlug = true,
  allowTranslation = true,
}: TextBindings<keyof MerchantFields> & {
  regenerateSlug?: () => void
  showSlug?: boolean
  allowTranslation?: boolean
}) {
  const { t } = useTranslation()
  const [translate, setTranslate] = useState(false)
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {allowTranslation && <TranslationConsent enabled={translate} onChange={setTranslate} />}
      {(
        [
          ['name', 'merchant_name'],
          ['business_type', 'merchant_type'],
          ['description', 'merchant_description'],
        ] as const
      ).map(([key, field]) => (
        <BilingualFields
          key={field}
          field={field}
          enabled={translate}
          labels={{ ar: t(`manage.fields.${key}_ar`), en: t(`manage.fields.${key}_en`) }}
          bind={(language) => bind(`${key}_${language}`)}
          read={(language) => read(`${key}_${language}`)}
          write={(language, value) => write(`${key}_${language}`, value)}
          required={!legacy && key !== 'description'}
          multiline={key === 'description'}
        />
      ))}
      {showSlug && (
        <div>
          <TextField label={t('manage.slug')} {...bind('slug')} required dir="ltr" />
          {regenerateSlug && (
            <Button variant="ghost" className="-mt-3 px-1.5 text-xs" onClick={regenerateSlug}>
              {t('manage.regenerateSlug')}
            </Button>
          )}
        </div>
      )}
      <TextField label={t('manage.phone')} {...bind('phone')} type="tel" dir="ltr" />
      <TextField label={t('auth.email')} {...bind('email')} type="email" dir="ltr" />
    </div>
  )
}

export function BranchInputs({
  bind,
  read,
  write,
  legacy = false,
  allowTranslation = true,
}: TextBindings<Exclude<keyof BranchFields, 'working_hours'>> & { allowTranslation?: boolean }) {
  const { t } = useTranslation()
  const [translate, setTranslate] = useState(false)
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {allowTranslation && <TranslationConsent enabled={translate} onChange={setTranslate} />}
      {(
        [
          ['name', 'branch_name'],
          ['address', 'branch_address'],
        ] as const
      ).map(([key, field]) => (
        <BilingualFields
          key={field}
          field={field}
          enabled={translate}
          labels={{ ar: t(`manage.fields.${key}_ar`), en: t(`manage.fields.${key}_en`) }}
          bind={(language) => bind(`${key}_${language}`)}
          read={(language) => read(`${key}_${language}`)}
          write={(language, value) => write(`${key}_${language}`, value)}
          required={!legacy}
          multiline={key === 'address'}
        />
      ))}
      <TextField label={t('manage.phone')} {...bind('phone')} type="tel" dir="ltr" />
      <BranchLocation bind={bind} setCoordinate={write} />
    </div>
  )
}

export function OwnerInputs({ bind }: { bind: InputBindings<keyof OwnerFields> }) {
  const { t } = useTranslation()
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <TextField label={t('auth.fullName')} {...bind('full_name')} required autoComplete="off" />
      <TextField
        label={t('auth.username')}
        {...bind('username')}
        required
        autoComplete="off"
        dir="ltr"
      />
      <TextField
        label={t('auth.email')}
        {...bind('email')}
        required
        type="email"
        autoComplete="off"
        dir="ltr"
      />
    </div>
  )
}

export function NewPasswordField({
  label,
  field,
  error,
}: {
  label: string
  field: UseFormRegisterReturn
  error?: string
}) {
  const id = useId()
  return (
    <FormField id={id} label={label} error={error} required reserveErrorSpace>
      <PasswordInput
        {...field}
        id={id}
        autoComplete="new-password"
        required
        aria-invalid={Boolean(error) || undefined}
        aria-describedby={error ? `${id}-error` : undefined}
      />
    </FormField>
  )
}

export function WorkingHoursEditor({
  value,
  onChange,
  onBlur,
  error,
  focusRef,
}: {
  value: HoursDraft
  onChange: (value: HoursDraft) => void
  onBlur: () => void
  error?: string
  focusRef?: Ref<HTMLFieldSetElement>
}) {
  const { t } = useTranslation()
  const id = useId()
  const [selected, setSelected] = useState<Set<(typeof weekdays)[number]>>(() => new Set())
  const [times, setTimes] = useState({ opens: '', closes: '' })
  function apply(closed: boolean) {
    const next = { ...value }
    for (const day of selected) next[day] = closed ? [] : [{ id: crypto.randomUUID(), ...times }]
    onChange(next)
  }
  return (
    <fieldset
      ref={focusRef}
      tabIndex={-1}
      className="min-w-0 rounded-xl border border-border p-3 sm:p-4"
      aria-describedby={`${id}-help${error ? ` ${id}-error` : ''}`}
      onBlur={onBlur}
    >
      <legend className="px-1 text-sm font-bold">{t('manage.hours')}</legend>
      <p id={`${id}-help`} className="mb-3 text-sm text-muted-foreground">
        {t('manage.hoursHelp')}
      </p>
      <fieldset className="mb-3 grid min-w-0 gap-2 rounded-lg border border-border p-3">
        <legend className="px-1 text-sm font-semibold">{t('manage.bulk.title')}</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {weekdays.map((day) => (
            <label key={day} className="flex min-h-11 items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={selected.has(day)}
                className="size-4 accent-primary"
                onChange={(event) => {
                  const next = new Set(selected)
                  if (event.currentTarget.checked) next.add(day)
                  else next.delete(day)
                  setSelected(next)
                }}
              />
              {t(`manage.days.${day}`)}
            </label>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="ghost" onClick={() => setSelected(new Set(weekdays))}>
            {t('manage.bulk.all')}
          </Button>
          <Button variant="ghost" disabled={!selected.size} onClick={() => setSelected(new Set())}>
            {t('manage.bulk.clear')}
          </Button>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {(['opens', 'closes'] as const).map((field) => (
            <label key={field} className="grid min-w-0 gap-1 text-sm font-semibold">
              {t(`manage.bulk.${field}`)}
              <input
                type="time"
                dir="ltr"
                className="auth-input min-w-0"
                value={times[field]}
                onChange={(event) => setTimes({ ...times, [field]: event.currentTarget.value })}
              />
            </label>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            disabled={!selected.size || !validInterval(times.opens, times.closes)}
            onClick={() => apply(false)}
          >
            {t('manage.bulk.apply')}
          </Button>
          <Button variant="outline" disabled={!selected.size} onClick={() => apply(true)}>
            {t('manage.bulk.close')}
          </Button>
        </div>
      </fieldset>
      <details className="mb-3 rounded-lg border border-border px-3">
        <summary className="min-h-11 cursor-pointer py-2.5 text-sm font-semibold">
          {t('manage.bulk.summary')}
        </summary>
        <dl className="grid gap-2 pb-3 text-sm sm:grid-cols-2">
          {weekdays.map((day) => (
            <div key={day} className="min-w-0">
              <dt className="font-medium">{t(`manage.days.${day}`)}</dt>
              <dd className="text-muted-foreground">
                {value[day]?.length
                  ? value[day].map(({ id: intervalId, opens, closes }) => (
                      <div key={intervalId}>
                        {validInterval(opens, closes) ? (
                          <>
                            <bdi>
                              {opens} – {closes}
                            </bdi>
                            {closes < opens && ` ${t('manage.bulk.overnight')}`}
                          </>
                        ) : (
                          t('manage.hoursInvalid')
                        )}
                      </div>
                    ))
                  : t(value[day] ? 'manage.hoursMode.closed' : 'manage.hoursMode.unknown')}
              </dd>
            </div>
          ))}
        </dl>
      </details>
      <div className="divide-y divide-border">
        {weekdays.map((day) => {
          const intervals = value[day]
          const mode = intervals === undefined ? 'unknown' : intervals.length ? 'open' : 'closed'
          return (
            <fieldset
              key={day}
              className="grid min-w-0 gap-2 py-2.5 sm:grid-cols-[minmax(8rem,0.34fr)_1fr]"
            >
              <legend className="sr-only">{t(`manage.days.${day}`)}</legend>
              <label className="grid content-start gap-1 text-sm font-semibold">
                {t(`manage.days.${day}`)}
                <select
                  value={mode}
                  className="min-h-11 min-w-0 rounded-lg border border-border-strong bg-surface px-2 font-normal"
                  onChange={(event) => {
                    const next = { ...value }
                    if (event.currentTarget.value === 'unknown') delete next[day]
                    else
                      next[day] =
                        event.currentTarget.value === 'open'
                          ? [{ id: crypto.randomUUID(), opens: '', closes: '' }]
                          : []
                    onChange(next)
                  }}
                >
                  {(['unknown', 'closed', 'open'] as const).map((option) => (
                    <option key={option} value={option}>
                      {t(`manage.hoursMode.${option}`)}
                    </option>
                  ))}
                </select>
              </label>
              {mode === 'open' && (
                <div className="grid min-w-0 gap-2">
                  {intervals?.map(({ id: intervalId, opens, closes }) => (
                    <div
                      key={intervalId}
                      className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] items-end gap-1.5"
                    >
                      {(['opens', 'closes'] as const).map((field) => (
                        <label key={field} className="grid min-w-0 gap-1 text-xs font-semibold">
                          {t(`manage.${field}`)}
                          <input
                            className="auth-input min-w-0 px-1.5"
                            type="time"
                            required
                            dir="ltr"
                            value={field === 'opens' ? opens : closes}
                            onChange={(event) => {
                              const next = event.currentTarget.value
                              onChange({
                                ...value,
                                [day]: intervals.map((entry) =>
                                  entry.id === intervalId ? { ...entry, [field]: next } : entry,
                                ),
                              })
                            }}
                          />
                        </label>
                      ))}
                      <Button
                        variant="ghost"
                        className="w-11 px-0"
                        aria-label={t('manage.removeInterval')}
                        onClick={() =>
                          onChange({
                            ...value,
                            [day]: intervals.filter((entry) => entry.id !== intervalId),
                          })
                        }
                      >
                        <X className="size-4" aria-hidden="true" />
                      </Button>
                    </div>
                  ))}
                  <Button
                    variant="ghost"
                    className="justify-self-start px-2 text-xs"
                    onClick={() =>
                      onChange({
                        ...value,
                        [day]: [
                          ...(intervals ?? []),
                          { id: crypto.randomUUID(), opens: '', closes: '' },
                        ],
                      })
                    }
                  >
                    <Plus className="size-4" aria-hidden="true" />
                    {t('manage.addInterval')}
                  </Button>
                </div>
              )}
            </fieldset>
          )
        })}
      </div>
      {error && (
        <p id={`${id}-error`} role="alert" className="mt-2 text-sm text-danger">
          {t(error)}
        </p>
      )}
    </fieldset>
  )
}
