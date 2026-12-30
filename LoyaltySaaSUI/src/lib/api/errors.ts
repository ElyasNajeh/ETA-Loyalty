import { isAxiosError, isCancel } from 'axios'
import type { components } from './generated'

type ErrorBody = components['schemas']['ErrorBody']
type FieldIssue = Pick<components['schemas']['FieldError'], 'field' | 'code'>

const statusMessages: Record<number, string> = {
  400: 'api.badRequest',
  401: 'api.unauthenticated',
  403: 'api.forbidden',
  404: 'api.notFound',
  405: 'api.method',
  409: 'api.conflict',
  413: 'api.tooLarge',
  415: 'api.unsupportedType',
  422: 'api.validation',
  429: 'api.rateLimit',
  500: 'api.server',
  503: 'api.unavailable',
}

const messages: ReadonlyMap<string, string> = new Map([
  ['STALE_SUBSCRIPTION_SETTINGS', 'billing.errors.STALE_SUBSCRIPTION_SETTINGS'],
  ['PRICE_LIMIT_EXCEEDED', 'billing.errors.PRICE_LIMIT_EXCEEDED'],
  ['STALE_PRICE_QUOTE', 'billing.errors.STALE_PRICE_QUOTE'],
  ['STALE_TRIAL_PREVIEW', 'billing.errors.STALE_TRIAL_PREVIEW'],
  ['PREPAID_COVERAGE_CONFLICT', 'billing.errors.PREPAID_COVERAGE_CONFLICT'],
  ['SUBSCRIPTION_ALREADY_PURCHASED', 'billing.errors.SUBSCRIPTION_ALREADY_PURCHASED'],
  ['PAID_PERIOD_REQUIRED', 'billing.errors.PAID_PERIOD_REQUIRED'],
  ['BRANCH_ALREADY_COVERED', 'billing.errors.BRANCH_ALREADY_COVERED'],
  ['CUSTOM_PRICE_REQUIRED', 'billing.errors.CUSTOM_PRICE_REQUIRED'],
  ['WRONG_PURCHASE_TYPE', 'billing.errors.WRONG_PURCHASE_TYPE'],
  ['INVALID_CREDENTIALS', 'auth.invalidCredentials'],
  ['INCORRECT_CURRENT_PASSWORD', 'auth.passwordRejected'],
  ['USERNAME_IN_USE', 'api.usernameInUse'],
  ['EMAIL_IN_USE', 'api.emailInUse'],
  ['EMAIL_CODE_INVALID', 'auth.emailVerification.invalid'],
  ['EMAIL_CODE_LOCKED', 'auth.emailVerification.locked'],
  ['EMAIL_VERIFICATION_REQUIRED', 'auth.emailVerification.required'],
  ['EMAIL_DELIVERY_UNAVAILABLE', 'auth.emailVerification.deliveryFailed'],
  ['EMAIL_RESEND_WAIT', 'auth.emailVerification.cooldown'],
  ['EMAIL_SEND_LIMIT', 'api.rateLimit'],
  ['EMAIL_UNCHANGED', 'auth.emailVerification.unchanged'],
  ['MERCHANT_SLUG_IN_USE', 'api.slugInUse'],
  ['SUBSCRIPTION_REQUIRED', 'api.subscription'],
  ['SUBSCRIPTION_EXPIRED', 'api.subscription'],
  ['BRANCH_NOT_COVERED', 'api.subscription'],
  ['LOYALTY_BALANCES_OUTSTANDING', 'owner.switchBlocked'],
  ['STALE_LOYALTY_SETTINGS', 'owner.staleProgram'],
  ['ACTIVE_REWARD_CONFLICT', 'owner.activeRewardConflict'],
  ['VOUCHER_AMOUNT_REQUIRED', 'owner.voucherInvalidAmount'],
  ['LOYALTY_PRODUCT_UNAVAILABLE', 'owner.productUnavailable'],
])

function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value))
    : undefined
}

function machineCode(value: unknown) {
  return typeof value === 'string' && /^[a-zA-Z][a-zA-Z0-9_]{0,79}$/.test(value) ? value : undefined
}

function safeField(value: unknown): string | undefined {
  if (
    typeof value !== 'string' ||
    value.length > 160 ||
    !/^(?:[a-zA-Z_][a-zA-Z0-9_]*|\d+)(?:\.(?:[a-zA-Z_][a-zA-Z0-9_]*|\d+))*$/.test(value)
  )
    return
  if (value.split('.').some((part) => ['__proto__', 'prototype', 'constructor'].includes(part)))
    return
  return value
}

export function retryAt(header: unknown, now = Date.now()): number | undefined {
  if (typeof header !== 'string' || header.length > 80) return
  if (/^\d{1,9}$/.test(header)) return now + Number(header) * 1000
  const parsed = Date.parse(header)
  return Number.isFinite(parsed) ? Math.max(now, parsed) : undefined
}

type ErrorKind = 'http' | 'network' | 'timeout' | 'cancelled' | 'unknown'
interface ErrorInfo {
  status?: number
  code?: ErrorBody['code']
  requestId?: string
  retryAt?: number
  fields?: readonly FieldIssue[]
}

export class ApiError extends Error {
  readonly kind: ErrorKind
  readonly messageKey: string
  readonly info: ErrorInfo

  constructor(kind: ErrorKind, messageKey: string, info: ErrorInfo = {}) {
    super(messageKey)
    this.name = 'ApiError'
    this.kind = kind
    this.messageKey = messageKey
    this.info = info
  }
}

export function normalizeApiError(error: unknown) {
  if (error instanceof ApiError) return error
  if (isCancel(error)) return new ApiError('cancelled', 'api.cancelled')
  if (!isAxiosError<unknown>(error)) return new ApiError('unknown', 'api.server')
  const { response } = error
  if (!response) {
    return error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT'
      ? new ApiError('timeout', 'api.timeout')
      : new ApiError('network', 'api.network')
  }
  const body = object(response.data)
  const code = machineCode(body?.code)
  const fields: FieldIssue[] = []
  if (Array.isArray(body?.field_errors)) {
    for (const item of body.field_errors.slice(0, 100)) {
      const issue = object(item)
      const field = safeField(issue?.field)
      const issueCode = machineCode(issue?.code)
      if (field && issueCode) fields.push({ field, code: issueCode })
    }
  }
  const requestId: unknown = body?.request_id || response.headers['x-request-id']
  return new ApiError(
    'http',
    (code && messages.get(code)) || statusMessages[response.status] || 'api.server',
    {
      status: response.status,
      code,
      requestId:
        typeof requestId === 'string' && /^[\da-f-]{16,64}$/i.test(requestId)
          ? requestId
          : undefined,
      retryAt: retryAt(response.headers['retry-after']),
      fields,
    },
  )
}

export function fieldMessage(code: string) {
  if (messages.has(code)) return messages.get(code) ?? 'validation.invalid'
  if (code === 'translation_required') return 'validation.translationRequired'
  if (code === 'missing') return 'validation.required'
  return 'validation.invalid'
}
