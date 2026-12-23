import { useEffect, useState } from 'react'
import { searchDelay } from '@/lib/api/list-state'

export function useDebouncedValue<Value>(value: Value, delay = searchDelay) {
  const [result, setResult] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setResult(value), delay)
    return () => window.clearTimeout(timer)
  }, [delay, value])
  return result
}
