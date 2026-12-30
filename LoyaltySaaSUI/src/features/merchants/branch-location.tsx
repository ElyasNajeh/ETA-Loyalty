import { LocateFixed } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { UseFormRegisterReturn } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'

type Coordinate = 'latitude' | 'longitude'

export function BranchLocation({
  title,
  required = false,
  bind,
  setCoordinate,
}: {
  title?: string
  required?: boolean
  bind: (field: Coordinate) => { field: UseFormRegisterReturn; error?: string }
  setCoordinate: (field: Coordinate, value: string) => void
}) {
  const { t } = useTranslation()
  const request = useRef(0)
  const active = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string>()
  const [accuracy, setAccuracy] = useState<number>()

  useEffect(
    () => () => {
      request.current += 1
    },
    [],
  )

  function locate() {
    if (active.current) return
    setError(undefined)
    setAccuracy(undefined)
    if (!window.isSecureContext || !navigator.geolocation) {
      setError(window.isSecureContext ? 'unsupported' : 'insecure')
      return
    }
    const id = ++request.current
    active.current = true
    setPending(true)
    function finish() {
      if (id !== request.current) return false
      active.current = false
      setPending(false)
      return true
    }
    try {
      navigator.geolocation.getCurrentPosition(
        ({ coords }) => {
          if (!finish()) return
          setCoordinate('latitude', coords.latitude.toFixed(7))
          setCoordinate('longitude', coords.longitude.toFixed(7))
          if (Number.isFinite(coords.accuracy) && coords.accuracy >= 0)
            setAccuracy(Math.round(coords.accuracy))
        },
        ({ code }) => {
          if (finish()) setError(code === 1 ? 'denied' : code === 3 ? 'timeout' : 'unavailable')
        },
        { enableHighAccuracy: true, timeout: 10_000, maximumAge: 0 },
      )
    } catch {
      if (finish()) setError('unavailable')
    }
  }

  return (
    <fieldset className="grid min-w-0 gap-2 rounded-lg border border-border p-3 col-span-full">
      <legend className="px-1 text-sm font-bold">{title ?? t('manage.location.title')}</legend>
      <LoadingButton
        type="button"
        variant="outline"
        pending={pending}
        disabled={pending}
        className="justify-self-start"
        onClick={locate}
      >
        <LocateFixed className="size-4" aria-hidden="true" /> {t('manage.location.use')}
      </LoadingButton>
      {error && (
        <p role="status" className="text-sm text-danger">
          {t(`manage.location.${error}`)}
        </p>
      )}
      {accuracy !== undefined && (
        <p role="status" className="text-sm text-muted-foreground">
          {t('manage.location.accuracy', { count: accuracy })}
        </p>
      )}
      <div className="grid gap-2 sm:grid-cols-2">
        {(['latitude', 'longitude'] as const).map((coordinate) => {
          const { field, error: fieldError } = bind(coordinate)
          return (
            <TextField
              key={coordinate}
              required={required}
              label={t(`manage.${coordinate}`)}
              error={fieldError}
              inputMode="decimal"
              dir="ltr"
              field={{
                ...field,
                onChange(event) {
                  request.current += 1
                  active.current = false
                  setPending(false)
                  setAccuracy(undefined)
                  setError(undefined)
                  return field.onChange(event)
                },
              }}
            />
          )
        })}
      </div>
    </fieldset>
  )
}
