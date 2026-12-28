import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

export function FormField({
  id,
  label,
  required,
  error,
  reserveErrorSpace = false,
  children,
}: {
  id: string
  label: string
  required?: boolean
  error?: string
  reserveErrorSpace?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <div className="grid min-w-0 grid-cols-1 gap-2">
      <label htmlFor={id} className="text-sm font-semibold">
        {label}
        {required && (
          <span className="ms-1 text-danger" aria-hidden="true">
            *
          </span>
        )}
      </label>
      {children}
      {(error || reserveErrorSpace) && (
        <p
          id={`${id}-error`}
          role={error ? 'alert' : undefined}
          className={
            reserveErrorSpace ? '-mt-1 min-h-5 text-sm text-danger' : 'text-sm text-danger'
          }
        >
          {error && t(error)}
        </p>
      )}
    </div>
  )
}
