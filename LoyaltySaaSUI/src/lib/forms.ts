import { zodResolver } from '@hookform/resolvers/zod'
import { useRef } from 'react'
import {
  useForm,
  type DefaultValues,
  type FieldValues,
  type Path,
  type UseFormSetError,
} from 'react-hook-form'
import type { $ZodType } from 'zod/v4/core'
import { ApiError, fieldMessage } from './api/errors'

export function useValidatedForm<Input extends FieldValues, Output extends FieldValues>(
  schema: $ZodType<Output, Input>,
  defaultValues: DefaultValues<Input>,
) {
  return useForm<Input, undefined, Output>({
    defaultValues,
    resolver: zodResolver(schema),
    mode: 'onTouched',
    reValidateMode: 'onChange',
    shouldFocusError: true,
  })
}

export function mapFieldErrors<Values extends FieldValues>(
  error: ApiError,
  allowedFields: readonly Path<Values>[],
  setError: UseFormSetError<Values>,
) {
  const mapped = new Set<Path<Values>>()
  for (const issue of error.info.fields ?? []) {
    const field = allowedFields.find((candidate) => candidate === issue.field)
    if (field && !mapped.has(field)) {
      setError(
        field,
        { type: 'server', message: fieldMessage(issue.code) },
        { shouldFocus: mapped.size === 0 },
      )
      mapped.add(field)
    }
  }
  return mapped.size
}

export function useSubmissionLock() {
  const lock = useRef(false)
  return async (operation: () => Promise<void>) => {
    if (lock.current) return
    lock.current = true
    try {
      await operation()
    } finally {
      lock.current = false
    }
  }
}
