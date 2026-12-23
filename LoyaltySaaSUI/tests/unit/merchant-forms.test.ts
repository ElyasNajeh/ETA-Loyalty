import { expect, test } from 'vitest'
import {
  branchDefaults,
  branchPayload,
  branchSchema,
  editBranchSchema,
  editMerchantSchema,
  merchantChanges,
  merchantDefaults,
  merchantSlug,
  wizardDefaults,
  wizardSchema,
} from '@/features/merchants/forms'

test('wizard validates bilingual pairs, optional descriptions, and password confirmation', () => {
  const draft = {
    merchant: {
      ...merchantDefaults,
      name_ar: 'المتجر',
      name_en: 'Market',
      business_type_ar: 'تجزئة',
      business_type_en: 'Retail',
      slug: 'new-market',
    },
    owner: {
      full_name: 'New owner',
      username: 'owner.new',
      email: 'owner@example.com',
      password: 'exact password',
      confirmation: 'exact password',
    },
    first_branch: {
      ...branchDefaults,
      name_ar: 'الفرع',
      name_en: 'Branch',
      address_ar: 'العنوان',
      address_en: 'Address',
    },
  }
  expect(wizardSchema.safeParse(wizardDefaults).success).toBe(false)
  expect(wizardSchema.safeParse(draft).success).toBe(true)
  expect(
    wizardSchema.safeParse({ ...draft, merchant: { ...draft.merchant, description_ar: 'وصف' } })
      .success,
  ).toBe(false)
  expect(
    wizardSchema.safeParse({
      ...draft,
      owner: { ...draft.owner, confirmation: 'different password' },
    }).success,
  ).toBe(false)
})

test('branch dates preserve overnight and closed hours without sending input keys or proximity settings', () => {
  const branch = {
    ...branchDefaults,
    name_ar: 'الفرع',
    name_en: 'Branch',
    address_ar: 'العنوان',
    address_en: 'Address',
    latitude: '31.5',
    longitude: '-180',
    working_hours: { mon: [{ id: 'ui-only', opens: '19:00', closes: '02:00' }], tue: [] },
  }
  expect(branchSchema.safeParse(branch).success).toBe(true)
  expect(branchPayload(branch)).toEqual({
    name_ar: 'الفرع',
    name_en: 'Branch',
    address_ar: 'العنوان',
    address_en: 'Address',
    phone: null,
    latitude: 31.5,
    longitude: -180,
    working_hours: { mon: [{ opens: '19:00', closes: '02:00' }], tue: [] },
  })
  expect(branchSchema.safeParse({ ...branch, latitude: '90.001' }).success).toBe(false)
  expect(branchSchema.safeParse({ ...branch, longitude: '' }).success).toBe(false)
  expect(branchSchema.safeParse({ ...branch, latitude: '', longitude: '' }).success).toBe(true)
  expect(
    editBranchSchema({ ...branch, longitude: '' }).safeParse({ ...branch, longitude: '' }).success,
  ).toBe(true)
  expect(
    branchSchema.safeParse({
      ...branch,
      working_hours: { mon: [{ id: 'adjusted', opens: '05:00', closes: '05:00' }] },
    }).success,
  ).toBe(false)
  expect(branchPayload({ ...branch, working_hours: {} }).working_hours).toBeNull()
})

test('automatic slugs fold Latin accents and separators without adding a suffix', () => {
  expect(merchantSlug('  Ihmom — Store / 2026 ')).toBe('ihmom-store-2026')
  expect(merchantSlug('Crème & Café متجر')).toBe('creme-cafe')
  expect(merchantSlug(' متجر ✓ ')).toBe('')
  expect(merchantSlug(`${'a'.repeat(119)} part`)).toBe('a'.repeat(119))
})

test('editing legacy data leaves untranslated fields untouched until both translations are entered', () => {
  const original = { ...merchantDefaults, slug: 'legacy', phone: '+970 555' }
  const schema = editMerchantSchema(original)
  const contactEdit = { ...original, phone: '', email: 'staff@example.com' }
  expect(schema.safeParse(contactEdit).success).toBe(true)
  expect(merchantChanges(contactEdit, original)).toEqual({
    phone: null,
    email: 'staff@example.com',
  })
  expect(schema.safeParse({ ...contactEdit, name_en: 'English only' }).success).toBe(false)
  expect(
    merchantChanges({ ...contactEdit, name_ar: 'متجر', name_en: 'Market' }, original),
  ).toMatchObject({ name_ar: 'متجر', name_en: 'Market' })
  const branch = editBranchSchema(branchDefaults)
  expect(branch.safeParse({ ...branchDefaults, phone: '123 123' }).success).toBe(true)
  expect(branch.safeParse({ ...branchDefaults, address_en: 'English only' }).success).toBe(false)
})
