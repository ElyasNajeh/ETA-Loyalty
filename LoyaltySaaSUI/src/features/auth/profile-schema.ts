import * as z from 'zod/mini'
import type { ProfileInput } from './contracts'
import { currentPassword } from './schemas'

export const accountFields = {
  full_name: z.string().check(
    z.refine((value) => value.trim().length > 0, 'validation.required'),
    z.refine(
      (value) => [...value.trim()].length <= 200 && !/\p{Cc}/u.test(value.trim()),
      'validation.invalid',
    ),
  ),
  username: z.string().check(
    z.refine((value) => value.trim().length > 0, 'validation.required'),
    z.refine((value) => {
      const clean = value.trim().normalize('NFC')
      return (
        [...clean].length <= 100 &&
        /^[\p{L}\p{M}\p{N}._-]+$/u.test(clean) &&
        /[\p{L}\p{N}]/u.test(clean)
      )
    }, 'auth.usernameFormat'),
  ),
  email: z.string().check(
    z.refine((value) => value.trim().length > 0, 'validation.required'),
    z.refine(
      (value) =>
        [...value.trim()].length <= 255 && /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/u.test(value.trim()),
      'validation.email',
    ),
  ),
}

export const profileSchema: z.ZodMiniType<ProfileInput, ProfileInput> = z.object({
  ...accountFields,
  current_password: currentPassword,
})
