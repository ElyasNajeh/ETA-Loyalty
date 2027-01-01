import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { SearchInput } from '@/components/shared/list-controls'
import { useDebouncedValue } from '@/hooks/use-debounced-value'
import { useSubmissionLock } from '@/lib/forms'

test('text search publishes only the latest value after 350 ms', () => {
  vi.useFakeTimers()
  const { result, rerender, unmount } = renderHook((value) => useDebouncedValue(value), {
    initialProps: '',
  })
  rerender('a')
  act(() => vi.advanceTimersByTime(349))
  expect(result.current).toBe('')
  rerender('ab')
  act(() => vi.advanceTimersByTime(349))
  expect(result.current).toBe('')
  act(() => vi.advanceTimersByTime(1))
  expect(result.current).toBe('ab')
  rerender('abc')
  unmount()
  expect(vi.getTimerCount()).toBe(0)
})

test('shared search debounces the latest text and cancels pending edits on navigation', () => {
  vi.useFakeTimers()
  const onChange = vi.fn()
  const field = (value: string) => <SearchInput label="Search" value={value} onChange={onChange} />
  const { rerender, unmount } = render(field(''))
  const input = screen.getByRole('searchbox', { name: 'Search' })
  fireEvent.change(input, { target: { value: 'ced' } })
  act(() => vi.advanceTimersByTime(349))
  expect(onChange).not.toHaveBeenCalled()
  fireEvent.change(input, { target: { value: ' أرز 2026 ' } })
  act(() => vi.advanceTimersByTime(349))
  expect(onChange).not.toHaveBeenCalled()
  act(() => vi.advanceTimersByTime(1))
  expect(onChange).toHaveBeenCalledExactlyOnceWith('أرز 2026')

  rerender(field('أرز 2026'))
  fireEvent.change(input, { target: { value: 'obsolete' } })
  rerender(field('saved filter'))
  act(() => vi.advanceTimersByTime(350))
  expect(input).toHaveValue('saved filter')
  expect(onChange).toHaveBeenCalledOnce()
  fireEvent.change(input, { target: { value: '' } })
  act(() => vi.advanceTimersByTime(350))
  expect(onChange).toHaveBeenLastCalledWith('')
  unmount()
  expect(vi.getTimerCount()).toBe(0)
})

test('submission lock blocks duplicate calls immediately and unlocks after a failed request', async () => {
  const { result } = renderHook(useSubmissionLock)
  const pending = Promise.withResolvers<void>()
  const submit = vi.fn(() => pending.promise)
  const operation = result.current(submit)
  await result.current(submit)
  expect(submit).toHaveBeenCalledOnce()
  pending.reject(new Error('synthetic request failure'))
  await expect(operation).rejects.toThrow('synthetic request failure')
  await result.current(async () => {})
  await expect(result.current(submit)).rejects.toThrow('synthetic request failure')
  expect(submit).toHaveBeenCalledTimes(2)
})
