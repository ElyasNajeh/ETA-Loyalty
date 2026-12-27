import { useId } from 'react'
import type { UseFormRegisterReturn } from 'react-hook-form'
import { FormField } from './form-field'

export function TextField({
  label,
  field,
  error,
  required,
  readOnly,
  multiline,
  type = 'text',
  autoComplete,
  inputMode,
  max,
  dir = 'auto',
}: {
  label: string
  field: UseFormRegisterReturn
  error?: string
  required?: boolean
  readOnly?: boolean
  multiline?: boolean
  type?: string
  autoComplete?: string
  inputMode?: 'tel' | 'decimal' | 'email' | 'numeric'
  max?: string
  dir?: 'auto' | 'ltr'
}) {
  const id = useId()
  const props = {
    ...field,
    id,
    required,
    readOnly,
    dir,
    autoComplete,
    inputMode,
    'aria-invalid': Boolean(error) || undefined,
    'aria-describedby': error ? `${id}-error` : undefined,
  }
  return (
    <FormField id={id} label={label} required={required} error={error} reserveErrorSpace>
      {multiline ? (
        <textarea {...props} rows={3} className="auth-input py-2.5" />
      ) : (
        <input {...props} type={type} max={max} className="auth-input" />
      )}
    </FormField>
  )
}
