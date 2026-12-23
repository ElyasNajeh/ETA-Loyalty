import { formatCurrency, formatDate } from '@/lib/format'
import type { Language } from '@/features/preferences/preferences'

export function usdCents(value: string): bigint | undefined {
  const parts = /^(\d{1,10})(?:\.(\d{1,2}))?$/.exec(value.trim())
  if (!parts?.[1]) return
  return BigInt(parts[1]) * 100n + BigInt((parts[2] ?? '').padEnd(2, '0'))
}

export function fromCents(value: bigint): string {
  const digits = (value < 0n ? -value : value).toString().padStart(3, '0')
  return `${value < 0n ? '-' : ''}${digits.slice(0, -2)}.${digits.slice(-2)}`
}

export function adjustment(original: string | null | undefined, final: string | null | undefined) {
  if (original == null || final == null) return
  const first = usdCents(original)
  const paid = usdCents(final)
  if (first === undefined || paid === undefined || first === paid) return
  return { decrease: paid < first, amount: fromCents(paid < first ? first - paid : paid - first) }
}

export function whatsappLink(phone: string | null | undefined, message: string) {
  if (!phone || !/^\+[1-9][0-9]{7,14}$/.test(phone)) return
  const url = new URL(`https://wa.me/${phone.slice(1)}`)
  url.searchParams.set('text', message)
  return url.href
}

export const money = (amount: string | null | undefined, language: Language) =>
  amount == null ? '—' : formatCurrency(amount, 'USD', language)
export const date = (value: string | null | undefined, language: Language, time = false) =>
  value ? formatDate(value, language, time) : '—'
