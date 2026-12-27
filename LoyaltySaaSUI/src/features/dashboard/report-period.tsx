import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import {
  dateValue,
  defaultPreset,
  presets,
  validDates,
  type Preset,
  type ReportPeriod,
} from './period'

export function PeriodSelector({
  value,
  update,
  options = presets,
}: {
  value: ReportPeriod
  update: (period: ReportPeriod) => void
  options?: readonly Preset[]
}) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<Preset>(value.preset)
  const [start, setStart] = useState('start_date' in value ? value.start_date : '')
  const [end, setEnd] = useState('end_date' in value ? value.end_date : '')
  const [invalid, setInvalid] = useState(false)
  return (
    <form
      className="flex min-w-0 flex-wrap items-end gap-2"
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        if (mode !== 'CUSTOM_RANGE') return
        if (validDates(start, end)) {
          setInvalid(false)
          update({ preset: mode, start_date: start, end_date: end })
        } else {
          setInvalid(true)
          const input = event.currentTarget.elements.namedItem(
            !Number.isFinite(dateValue(start)) ? 'start' : 'end',
          )
          if (input instanceof HTMLInputElement) input.focus()
        }
      }}
    >
      <label className="grid gap-1 text-sm font-semibold">
        {t('dashboard.period')}
        <select
          className="auth-input"
          value={mode}
          onChange={(event) => {
            const next = options.find((item) => item === event.target.value) ?? defaultPreset
            setMode(next)
            setInvalid(false)
            if (next !== 'CUSTOM_RANGE') update({ preset: next })
          }}
        >
          {options.map((preset) => (
            <option key={preset} value={preset}>
              {t(`dashboard.preset.${preset}`)}
            </option>
          ))}
        </select>
      </label>
      {mode === 'CUSTOM_RANGE' && (
        <>
          <label className="grid gap-1 text-sm font-semibold">
            {t('dashboard.start')}{' '}
            <input
              className="auth-input"
              type="date"
              name="start"
              dir="ltr"
              value={start}
              required
              aria-invalid={invalid || undefined}
              aria-describedby={invalid ? 'dashboard-period-error' : undefined}
              onChange={(event) => setStart(event.target.value)}
            />
          </label>
          <label className="grid gap-1 text-sm font-semibold">
            {t('dashboard.end')}{' '}
            <input
              className="auth-input"
              type="date"
              name="end"
              dir="ltr"
              value={end}
              required
              aria-invalid={invalid || undefined}
              aria-describedby={invalid ? 'dashboard-period-error' : undefined}
              onChange={(event) => setEnd(event.target.value)}
            />
          </label>
          <Button type="submit" variant="outline">
            {t('dashboard.apply')}
          </Button>
          {invalid && (
            <p id="dashboard-period-error" role="alert" className="w-full text-sm text-danger">
              {t('dashboard.invalidDates')}
            </p>
          )}
        </>
      )}
    </form>
  )
}
