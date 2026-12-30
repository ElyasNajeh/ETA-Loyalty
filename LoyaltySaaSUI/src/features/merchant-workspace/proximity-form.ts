import * as z from 'zod/mini'
import type { Schema } from './api'

const coordinate = (max: number) =>
  z.string().check(
    z.trim(),
    z.refine(
      (value) =>
        !value || (/^-?\d{1,3}(?:\.\d{1,7})?$/.test(value) && Math.abs(Number(value)) <= max),
      'owner.proximityCoordinates',
    ),
  )
const label = z
  .string()
  .check(
    z.trim(),
    z.maxLength(80, 'owner.labelLength'),
    z.regex(/^[^\p{Cc}]*$/u, 'validation.invalid'),
  )
const message = z.string().check(z.trim(), z.maxLength(1000, 'validation.invalid'))
const pair = { latitude: coordinate(90), longitude: coordinate(180) }
export const blankLocation = { latitude: '', longitude: '', label: '' }
export const proximitySchema = z
  .object({
    ...pair,
    location_label: label,
    approach_locations: z.array(z.object({ ...pair, label })).check(z.maxLength(9)),
    apple_proximity_enabled: z.boolean(),
    google_proximity_enabled: z.boolean(),
    proximity_radius: z.string().check(
      z.trim(),
      z.refine(
        (v) => /^\d+$/.test(v) && Number(v) > 0 && Number(v) <= 2147483647,
        'owner.radiusInvalid',
      ),
    ),
    proximity_message_ar: message,
    proximity_message_en: message,
  })
  .check(
    z.superRefine((draft, ctx) => {
      const enabled = draft.apple_proximity_enabled || draft.google_proximity_enabled
      const points = [draft, ...draft.approach_locations]
      const extras = draft.approach_locations
      if (enabled && !extras.length)
        ctx.addIssue({
          code: 'custom',
          path: ['approach_locations'],
          message: 'owner.secondRequired',
        })
      points.forEach((point, index) => {
        const prefix = index ? ['approach_locations', index - 1] : []
        if (
          !enabled &&
          !point.latitude &&
          !point.longitude &&
          (index === 0
            ? !extras.some((item) => item.latitude || item.longitude)
            : extras.length === 1 && !extras[0]?.label)
        )
          return
        for (const key of ['latitude', 'longitude'] as const) {
          if (!point[key])
            ctx.addIssue({
              code: 'custom',
              path: [...prefix, key],
              message: 'owner.proximityCoordinates',
            })
        }
        if (!point.latitude || !point.longitude) return
        if (
          points.slice(0, index).some((other) => {
            const lon = Math.abs(Number(point.longitude) - Number(other.longitude))
            return (
              other.latitude &&
              other.longitude &&
              Math.abs(Number(point.latitude) - Number(other.latitude)) <= 0.000001000001 &&
              Math.min(lon, 360 - lon) <= 0.000001000001
            )
          })
        )
          ctx.addIssue({
            code: 'custom',
            path: [...prefix, 'latitude'],
            message: 'owner.duplicatePoint',
          })
      })
      if (Boolean(draft.proximity_message_ar) !== Boolean(draft.proximity_message_en))
        ctx.addIssue({
          code: 'custom',
          path: [draft.proximity_message_ar ? 'proximity_message_en' : 'proximity_message_ar'],
          message: 'owner.proximityMessagePair',
        })
    }),
  )

// Number.toString uses exponential notation for coordinates near zero.
const formatCoordinate = (value?: number | null) =>
  value == null
    ? ''
    : value.toLocaleString('en-US', { useGrouping: false, maximumFractionDigits: 15 })

export function proximityValues(branch: Schema['BranchResponse']) {
  return {
    apple_proximity_enabled: branch.apple_proximity_enabled ?? branch.proximity_enabled,
    google_proximity_enabled: branch.google_proximity_enabled ?? branch.proximity_enabled,
    latitude: formatCoordinate(branch.latitude),
    longitude: formatCoordinate(branch.longitude),
    location_label: branch.location_label ?? '',
    proximity_radius: String(branch.proximity_radius ?? ''),
    approach_locations: branch.approach_locations?.length
      ? branch.approach_locations.map((point) => ({
          latitude: formatCoordinate(point.latitude),
          longitude: formatCoordinate(point.longitude),
          label: point.label ?? '',
        }))
      : [{ ...blankLocation }],
    proximity_message_ar: branch.proximity_message_ar ?? '',
    proximity_message_en: branch.proximity_message_en ?? '',
  }
}

export function proximityPatch(
  draft: z.infer<typeof proximitySchema>,
  messagesChanged: boolean,
): Schema['BranchUpdate'] {
  return {
    apple_proximity_enabled: draft.apple_proximity_enabled,
    google_proximity_enabled: draft.google_proximity_enabled,
    latitude: draft.latitude ? Number(draft.latitude) : null,
    longitude: draft.longitude ? Number(draft.longitude) : null,
    location_label: draft.location_label || null,
    proximity_radius: Number(draft.proximity_radius),
    approach_locations: draft.approach_locations
      .filter((point) => point.latitude && point.longitude)
      .map((point) => ({
        latitude: Number(point.latitude),
        longitude: Number(point.longitude),
        label: point.label || null,
      })),
    ...(messagesChanged
      ? {
          proximity_message_ar: draft.proximity_message_ar || null,
          proximity_message_en: draft.proximity_message_en || null,
        }
      : {}),
  }
}
