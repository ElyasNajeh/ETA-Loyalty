import { useId } from 'react'
import type { ControllerRenderProps, FieldValues, Path } from 'react-hook-form'
import { useTranslation } from 'react-i18next'

export function BirthdayField<T extends FieldValues, Name extends Path<T>>({
  field,
  error,
}: {
  field: ControllerRenderProps<T, Name>
  error?: string
}) {
  const { t } = useTranslation()
  const id = useId()
  const parts = String(field.value).split('-')
  function update(index: number, value: string) {
    const next = [parts[0] ?? '', parts[1] ?? '', parts[2] ?? '']
    next[index] = value
    field.onChange(next.some(Boolean) ? next.join('-') : '')
  }

  return (
    <fieldset
      className="grid min-w-0 gap-1"
      aria-describedby={`${id}-help${error ? ` ${id}-error` : ''}`}
    >
      <legend className="text-sm font-semibold">{t('monitor.birthDate')}</legend>
      <div className="grid min-w-0 grid-cols-3 gap-2">
        {(['day', 'month', 'year'] as const).map((part, order) => {
          const index = 2 - order
          const width = index ? 2 : 4
          const value = parts[index] ?? ''
          return (
            <label className="grid min-w-0 gap-1 text-xs" key={part}>
              {t(`monitor.birthPart.${part}`)}
              <input
                ref={order === 0 ? field.ref : undefined}
                className="auth-input min-w-0 px-2"
                autoComplete={`bday-${part}`}
                inputMode="numeric"
                dir="ltr"
                maxLength={width}
                value={value}
                aria-invalid={Boolean(error)}
                onChange={(event) =>
                  update(
                    index,
                    event.currentTarget.value
                      .replace(/[٠-٩۰-۹]/g, (digit) => String(digit.charCodeAt(0) & 15))
                      .replace(/[^0-9]/g, ''),
                  )
                }
                onBlur={() => {
                  if (index && value.length === 1) update(index, value.padStart(width, '0'))
                  field.onBlur()
                }}
              />
            </label>
          )
        })}
      </div>
      <p id={`${id}-help`} className="text-xs text-muted-foreground">
        {t('monitor.birthDateHelp')}
      </p>
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm text-danger">
          {t(error)}
        </p>
      )}
    </fieldset>
  )
}
