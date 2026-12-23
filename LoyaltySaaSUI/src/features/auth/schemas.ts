import * as z from 'zod/mini'
import type { LoginInput, PasswordInput } from './contracts'

function stringValue(min: number, max: number, minMessage = 'validation.required') {
  return z.string().check(
    z.refine((value) => [...value].length >= min, minMessage),
    z.refine((value) => [...value].length <= max, 'auth.tooLong'),
  )
}

const username = stringValue(1, 100).check(
  z.refine((value) => Boolean(value.trim()), 'validation.required'),
)
export const currentPassword = stringValue(1, 1024)
export const newPassword = stringValue(8, 1024, 'auth.passwordLength')

export const loginSchema: z.ZodMiniType<LoginInput, LoginInput> = z.object({
  username,
  password: currentPassword,
})

export const passwordSchema: z.ZodMiniType<PasswordInput, PasswordInput> = z
  .object({
    current_password: currentPassword,
    new_password: newPassword,
    password_confirmation: newPassword,
  })
  .check(
    z.refine((data) => data.password_confirmation === data.new_password, {
      path: ['password_confirmation'],
      error: 'auth.passwordMismatch',
    }),
    z.refine((data) => data.current_password !== data.new_password, {
      path: ['new_password'],
      error: 'auth.passwordUnchanged',
    }),
  )
