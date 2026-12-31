import { parsePhoneNumberFromString } from 'libphonenumber-js/max'
import * as z from 'zod/mini'
import { normalizePhoneCharacters } from './phone-characters'

const callingCodes = { PS: '970', IL: '972' } as const
export const phoneCountry = z.enum(['PS', 'IL'])
export type PhoneCountry = z.infer<typeof phoneCountry>
export const defaultPhoneCountry: PhoneCountry = 'PS'

export function normalizeCustomerPhone(value: string, country: PhoneCountry) {
  const input = normalizePhoneCharacters(value.trim())
  if (input.length > 48 || !/^\+?[0-9][0-9 ().-]*$/.test(input)) return
  const digits = input.replace(/[ ().-]/g, '')
  const international = digits.replace(/^00/, '+')
  const candidate = international.startsWith('+')
    ? international
    : `+${callingCodes[country]}${international.replace(/^0/, '')}`
  const parsed = parsePhoneNumberFromString(candidate, { extract: false })
  if (parsed?.number === candidate && parsed.isValid()) return parsed.number
}

export function validCustomerPhone(data: { phone: string; phoneCountry: PhoneCountry }) {
  return Boolean(normalizeCustomerPhone(data.phone, data.phoneCountry))
}

export const customerPhone = z.string().check(z.trim(), z.minLength(1, 'validation.required'))
