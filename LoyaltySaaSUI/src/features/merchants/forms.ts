import { normalizePhoneCharacters } from '@/lib/phone-characters'
import * as z from 'zod/mini'
import { accountFields } from '@/features/auth/profile-schema'
import { newPassword } from '@/features/auth/schemas'
import type {
  Branch,
  BranchCreate,
  Merchant,
  MerchantCreate,
  MerchantPatch,
  WorkingHours,
} from './api'

function text(max: number, required = false, multiline = false) {
  return z.string().check(
    z.refine((value) => !required || Boolean(value.trim()), 'validation.required'),
    z.refine((value) => [...value.trim()].length <= max, 'manage.length'),
    z.refine(
      (value) =>
        [...value.trim()].every((character) => {
          const code = character.charCodeAt(0)
          return (code >= 32 && code !== 127) || (multiline && '\r\n\t'.includes(character))
        }),
      'validation.invalid',
    ),
  )
}

const phone = text(40).check(
  z.refine((value) => {
    const clean = normalizePhoneCharacters(value).trim()
    return !clean || (/^\+?[0-9 ().-]+$/.test(clean) && /[0-9]/.test(clean))
  }, 'manage.phoneFormat'),
)
const optionalEmail = text(255).check(
  z.refine(
    (value) => !value.trim() || /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/u.test(value.trim()),
    'validation.email',
  ),
)
const coordinate = (limit: number) =>
  z.string().check(
    z.refine((value) => {
      const clean = value.trim()
      return !clean || (/^-?(?:\d+\.?\d*|\.\d+)$/.test(clean) && Math.abs(Number(clean)) <= limit)
    }, 'manage.coordinateRange'),
  )

const merchantShape = {
  name_ar: text(200, true),
  name_en: text(200, true),
  business_type_ar: text(120, true),
  business_type_en: text(120, true),
  description_ar: text(4000, false, true),
  description_en: text(4000, false, true),
  phone,
  email: optionalEmail,
  slug: text(120, true).check(
    z.refine((value) => /^[a-z0-9]+(?:-[a-z0-9]+)*$/i.test(value.trim()), 'manage.slugFormat'),
  ),
}
const descriptionPair = (data: { description_ar: string; description_en: string }) =>
  Boolean(data.description_ar.trim()) === Boolean(data.description_en.trim())
export const merchantSchema = z.object(merchantShape).check(
  z.refine(descriptionPair, {
    path: ['description_en'],
    error: 'validation.translationRequired',
  }),
)

export const weekdays = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
const clockTime = /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/
export const validInterval = (opens: string, closes: string) =>
  opens !== closes && clockTime.test(opens) && clockTime.test(closes)

export function merchantSlug(name: string) {
  return name
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 120)
    .replace(/-$/, '')
}
const interval = z.object({ id: z.string(), opens: z.string(), closes: z.string() })
const hours = z.partialRecord(z.enum(weekdays), z.array(interval))
const branchShape = {
  name_ar: text(200, true),
  name_en: text(200, true),
  address_ar: text(2000, true, true),
  address_en: text(2000, true, true),
  phone,
  latitude: coordinate(90),
  longitude: coordinate(180),
  working_hours: hours,
}
const validHours = z.refine<{ working_hours: WorkingHours }>(
  (data) =>
    Object.values(data.working_hours).every(
      (intervals) => intervals?.every(({ opens, closes }) => validInterval(opens, closes)) ?? true,
    ),
  { path: ['working_hours'], error: 'manage.hoursInvalid' },
)
function coordinatesTogether(unchanged?: { latitude: string; longitude: string }) {
  return (['latitude', 'longitude'] as const).map((field) =>
    z.refine<{ latitude: string; longitude: string }>(
      (value) => {
        const other = field === 'latitude' ? 'longitude' : 'latitude'
        return (
          Boolean(value[field].trim()) ||
          !value[other].trim() ||
          (value[field] === unchanged?.[field] && value[other] === unchanged[other])
        )
      },
      { path: [field], error: 'manage.coordinatePair' },
    ),
  )
}
export const branchSchema = z.object(branchShape).check(validHours, ...coordinatesTogether())

export const ownerSchema = z.object(accountFields)
export const ownerPasswordSchema = z
  .object({ new_password: newPassword, password_confirmation: newPassword })
  .check(
    z.refine((data) => data.new_password === data.password_confirmation, {
      path: ['password_confirmation'],
      error: 'auth.passwordMismatch',
    }),
  )
const wizardOwner = z
  .object({ ...accountFields, password: newPassword, confirmation: newPassword })
  .check(
    z.refine((data) => data.password === data.confirmation, {
      path: ['confirmation'],
      error: 'auth.passwordMismatch',
    }),
  )

export const wizardSchema = z.object({
  merchant: merchantSchema,
  owner: wizardOwner,
  first_branch: branchSchema,
})
export type MerchantFields = z.infer<typeof merchantSchema>
export type BranchFields = z.infer<typeof branchSchema>
export type HoursDraft = BranchFields['working_hours']
export type OwnerFields = z.infer<typeof ownerSchema>
export type WizardValues = z.infer<typeof wizardSchema>

export const merchantDefaults: MerchantFields = {
  name_ar: '',
  name_en: '',
  business_type_ar: '',
  business_type_en: '',
  description_ar: '',
  description_en: '',
  phone: '',
  email: '',
  slug: '',
}
export const branchDefaults: BranchFields = {
  name_ar: '',
  name_en: '',
  address_ar: '',
  address_en: '',
  phone: '',
  latitude: '',
  longitude: '',
  working_hours: {},
}
export const wizardDefaults: WizardValues = {
  merchant: merchantDefaults,
  owner: { full_name: '', username: '', email: '', password: '', confirmation: '' },
  first_branch: branchDefaults,
}

export function merchantFields(merchant: Merchant): MerchantFields {
  return {
    name_ar: merchant.name_ar ?? '',
    name_en: merchant.name_en ?? '',
    business_type_ar: merchant.business_type_ar ?? '',
    business_type_en: merchant.business_type_en ?? '',
    description_ar: merchant.description_ar ?? '',
    description_en: merchant.description_en ?? '',
    slug: merchant.slug,
    email: merchant.email ?? '',
    phone: merchant.phone ?? '',
  }
}

export function branchFields(branch: Branch): BranchFields {
  const workingHours: HoursDraft = {}
  for (const day of weekdays) {
    const intervals = branch.working_hours?.[day]
    if (intervals)
      workingHours[day] = intervals.map((item, index) => ({ ...item, id: `${day}-${index}` }))
  }
  return {
    name_ar: branch.name_ar ?? '',
    name_en: branch.name_en ?? '',
    address_ar: branch.address_ar ?? '',
    address_en: branch.address_en ?? '',
    phone: branch.phone ?? '',
    latitude: branch.latitude?.toString() ?? '',
    longitude: branch.longitude?.toString() ?? '',
    working_hours: workingHours,
  }
}

export function merchantPayload(
  values: MerchantFields,
): Omit<MerchantCreate, 'owner' | 'first_branch'> {
  return {
    ...values,
    phone: normalizePhoneCharacters(values.phone).trim() || null,
    email: values.email.trim() || null,
    description_ar: values.description_ar.trim() || null,
    description_en: values.description_en.trim() || null,
  }
}

export function branchPayload(
  values: BranchFields,
): Omit<BranchCreate, 'proximity_enabled' | 'proximity_radius'> {
  const coordinateValue = (value: string) => (value.trim() ? Number(value) : null)
  const workingHours: WorkingHours = {}
  for (const day of weekdays) {
    const intervals = values.working_hours[day]
    if (intervals) workingHours[day] = intervals.map(({ opens, closes }) => ({ opens, closes }))
  }
  return {
    ...values,
    phone: normalizePhoneCharacters(values.phone).trim() || null,
    latitude: coordinateValue(values.latitude),
    longitude: coordinateValue(values.longitude),
    working_hours: Object.keys(workingHours).length ? workingHours : null,
  }
}

// Preserve legacy translations and fields the administrator did not edit.
export function merchantChanges(values: MerchantFields, original: MerchantFields): MerchantPatch {
  const { phone, email, description_ar, description_en } = merchantPayload(values)
  const changed = (key: keyof MerchantFields) => values[key].trim() !== original[key].trim()
  return {
    ...(changed('name_ar') || changed('name_en')
      ? { name_ar: values.name_ar, name_en: values.name_en }
      : {}),
    ...(changed('business_type_ar') || changed('business_type_en')
      ? { business_type_ar: values.business_type_ar, business_type_en: values.business_type_en }
      : {}),
    ...(changed('description_ar') || changed('description_en')
      ? { description_ar, description_en }
      : {}),
    ...(changed('email') ? { email } : {}),
    ...(changed('phone') ? { phone } : {}),
    ...(changed('slug') ? { slug: values.slug } : {}),
  }
}

export function editMerchantSchema(original: MerchantFields) {
  return z
    .object({
      ...merchantShape,
      name_ar: text(200),
      name_en: text(200),
      business_type_ar: text(120),
      business_type_en: text(120),
    })
    .check(
      ...(['name', 'business_type'] as const).flatMap((key) =>
        (['ar', 'en'] as const).map((language) => {
          const field = `${key}_${language}` as const
          return z.refine<MerchantFields>(
            (data) =>
              (data[`${key}_ar`] === original[`${key}_ar`] &&
                data[`${key}_en`] === original[`${key}_en`]) ||
              Boolean(data[field].trim()),
            {
              path: [field],
              error: 'validation.translationRequired',
            },
          )
        }),
      ),
      z.refine(descriptionPair, {
        path: ['description_en'],
        error: 'validation.translationRequired',
      }),
    )
}

export function editBranchSchema(original: BranchFields) {
  return z
    .object({
      ...branchShape,
      name_ar: text(200),
      name_en: text(200),
      address_ar: text(2000, false, true),
      address_en: text(2000, false, true),
    })
    .check(
      validHours,
      ...coordinatesTogether(original),
      ...(['name', 'address'] as const).flatMap((key) =>
        (['ar', 'en'] as const).map((language) => {
          const field = `${key}_${language}` as const
          return z.refine<BranchFields>(
            (data) =>
              (data[`${key}_ar`] === original[`${key}_ar`] &&
                data[`${key}_en`] === original[`${key}_en`]) ||
              Boolean(data[field].trim()),
            { path: [field], error: 'validation.translationRequired' },
          )
        }),
      ),
    )
}
