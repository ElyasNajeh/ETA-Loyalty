import { expect, test } from 'vitest'
import {
  blankLocation,
  proximityPatch,
  proximitySchema,
} from '@/features/merchant-workspace/proximity-form'

const entrance = { latitude: '31.125', longitude: '35.4', label: ' Gate ' }
const branch = {
  latitude: '31.12',
  longitude: '35.4',
  location_label: 'Shop',
  apple_proximity_enabled: false,
  google_proximity_enabled: true,
  proximity_radius: '1000',
  proximity_message_ar: 'مرحبًا',
  proximity_message_en: 'Welcome',
  approach_locations: [entrance],
}

test('a legacy point can be turned off without fabricating another location', () => {
  const disabled = {
    ...branch,
    google_proximity_enabled: false,
    approach_locations: [blankLocation],
  }
  const patch = proximityPatch(proximitySchema.parse(disabled), false)
  expect(patch).toMatchObject({
    latitude: 31.12,
    longitude: 35.4,
    proximity_radius: 1000,
    approach_locations: [],
  })
  expect(patch).not.toHaveProperty('proximity_message_ar')
  expect(proximitySchema.safeParse({ ...disabled, apple_proximity_enabled: true }).success).toBe(
    false,
  )
  expect(proximitySchema.safeParse({ ...disabled, latitude: '', longitude: '' }).success).toBe(true)
})
test('validate both providers, coordinate pairs, labels, tolerance, radius and Apple translations', () => {
  for (const change of [
    { latitude: 'NaN' },
    { longitude: '181' },
    { latitude: '-90.001' },
    { latitude: '30.12345678' },
    { latitude: '31.125001' },
    { longitude: '' },
    { approach_locations: [] },
    {
      latitude: '0',
      longitude: '180',
      approach_locations: [{ latitude: '0', longitude: '-180', label: '' }],
    },
    { location_label: 'x'.repeat(81) },
    { proximity_radius: '0' },
    { proximity_message_en: '' },
    { approach_locations: [{ ...entrance, latitude: '' }] },
  ])
    expect(proximitySchema.safeParse({ ...branch, ...change }).success).toBe(false)
})
test('ten ordered locations save as a primary and nine approaches with trimmed private labels', () => {
  const approaches = Array.from({ length: 9 }, (_, index) => ({
    ...entrance,
    longitude: `35.4${index}`,
  }))
  const draft = { ...branch, approach_locations: approaches }
  const patch = proximityPatch(proximitySchema.parse(draft), true)
  expect(patch.approach_locations).toEqual(
    approaches.map((point) => ({
      latitude: 31.125,
      longitude: Number(point.longitude),
      label: 'Gate',
    })),
  )
  expect(patch.proximity_message_ar).toBe(branch.proximity_message_ar)
  expect(
    proximitySchema.safeParse({
      ...draft,
      approach_locations: [...approaches, { ...entrance, longitude: '35.49' }],
    }).success,
  ).toBe(false)
})
