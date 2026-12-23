import { apiRequest, type ApiRequestOptions } from '@/lib/api/client'
import { ApiError, normalizeApiError } from '@/lib/api/errors'
import {
  isCoverageError,
  isExpired,
  sameScope,
  type EmailChangeCode,
  type EmailChangeSent,
  type EmailChangeStart,
  type EmailChangeVerified,
  type Identity,
  type LoginInput,
  type PasswordInput,
  type ProfileInput,
} from './contracts'
import {
  announceSession,
  clearRotation,
  makeCookieLock,
  readSignal,
  startRotation,
} from './coordination'

type Notice = 'expired' | 'signedOut' | 'allSignedOut' | 'passwordChanged'
type State =
  | { status: 'checking' | 'signing-out' }
  | { status: 'guest'; notice?: Notice }
  | { status: 'authenticated'; identity: Identity }
  | { status: 'restricted' | 'unavailable'; error: ApiError; logout?: 'current' | 'all' }

const cancelled = () => new ApiError('cancelled', 'api.cancelled')

export function createSession() {
  let state: State = { status: 'checking' }
  let epoch = 0
  let verification = 0
  let verifiedSignal: string | null = null
  let observedSignal: string | null = null
  let requests = new AbortController()
  let recovery: { epoch: number; result: Promise<Identity> } | undefined
  let review: Promise<void> | undefined
  const listeners = new Set<() => void>()
  const lock = makeCookieLock()
  const observe = (change: string) => {
    observedSignal = change
  }

  function publish(next: State) {
    state = next
    listeners.forEach((listener) => listener())
  }

  function advance() {
    requests.abort()
    requests = new AbortController()
    epoch += 1
    return epoch
  }

  function checkEpoch(expected: number) {
    if (expected !== epoch) throw cancelled()
  }

  async function accept(identity: Identity, expected: number) {
    const currentSignal = await readSignal()
    checkEpoch(expected)
    if (!identity.is_active)
      throw new ApiError('http', 'api.unauthenticated', {
        status: 401,
        code: 'AUTHENTICATION_REQUIRED',
      })
    if (state.status === 'authenticated' && !sameScope(state.identity, identity)) advance()
    verification += 1
    verifiedSignal = currentSignal
    observedSignal = verifiedSignal
    publish({ status: 'authenticated', identity })
    return identity
  }

  async function verify(rotate: boolean, signal?: AbortSignal) {
    try {
      return await apiRequest<Identity>('/auth/me', { signal })
    } catch (failure) {
      if (!rotate || !isExpired(failure)) throw failure
      if (signal?.aborted) throw cancelled()
      const rotation = await startRotation()
      if (rotation === 'unavailable') throw failure
      if (rotation === 'uncertain') throw new ApiError('unknown', 'auth.refreshUncertain')
      // Once sent, a cookie write settles inside the lock, even if the UI moves on.
      if (signal?.aborted) {
        await clearRotation()
        throw cancelled()
      }
      try {
        const identity = await apiRequest<Identity>('/auth/refresh', { method: 'POST' })
        await clearRotation()
        return identity
      } catch (error) {
        if (error instanceof ApiError && (error.info.status === 401 || error.info.status === 403))
          await clearRotation()
        throw error
      }
    }
  }

  function inaccessible(error: ApiError, expected: number, expiredNotice: boolean) {
    if (expected !== epoch || error.kind === 'cancelled') return
    advance()
    if (isExpired(error))
      publish({ status: 'guest', notice: expiredNotice ? 'expired' : undefined })
    else publish({ status: isCoverageError(error) ? 'restricted' : 'unavailable', error })
  }

  function recover() {
    const expected = epoch
    if (recovery?.epoch === expected) return recovery.result
    const signal = requests.signal
    const result = lock(async () => {
      checkEpoch(expected)
      return accept(await verify(true, signal), expected)
    })
      .catch((failure: unknown) => {
        const error = normalizeApiError(failure)
        inaccessible(error, expected, state.status === 'authenticated')
        throw error
      })
      .finally(() => {
        if (recovery?.epoch === expected) recovery = undefined
      })
    recovery = { epoch: expected, result }
    return result
  }

  function restore() {
    if (state.status !== 'checking') {
      advance()
      publish({ status: 'checking' })
    }
    return recover().then(
      () => {},
      () => {},
    )
  }

  function recheck(restoreExpired = false) {
    if (review || state.status !== 'authenticated') return review
    const expected = epoch
    const signal = requests.signal
    const check = lock(async () => {
      checkEpoch(expected)
      await accept(await verify(false, signal), expected)
    }, 'shared')
      .catch(async (failure: unknown) => {
        const error = normalizeApiError(failure)
        if (isExpired(error)) {
          if (epoch === expected && restoreExpired) {
            await recover().then(
              () => {},
              () => {},
            )
          } else if (epoch === expected) {
            advance()
            publish({ status: 'unavailable', error })
          }
        } else if (isCoverageError(error)) inaccessible(error, expected, false)
      })
      .finally(() => {
        if (review === check) review = undefined
      })
    review = check
    return check
  }

  async function scopedRequest<Result>(path: string, options: ApiRequestOptions = {}) {
    if (state.status !== 'authenticated') throw cancelled()
    const expected = epoch
    const version = verification
    const signal = options.signal
      ? AbortSignal.any([options.signal, requests.signal])
      : requests.signal
    const attempt = () =>
      lock(async () => {
        const currentSignal = await readSignal()
        checkEpoch(expected)
        if (currentSignal !== verifiedSignal) {
          void restore()
          throw cancelled()
        }
        const result = await apiRequest<Result>(path, { ...options, signal })
        // Without Web Locks, a different tab can publish a cookie change during the request.
        const latestSignal = navigator.locks ? currentSignal : await readSignal()
        checkEpoch(expected)
        if (signal.aborted || latestSignal !== verifiedSignal) throw cancelled()
        return result
      }, 'shared')
    try {
      return await attempt()
    } catch (failure) {
      checkEpoch(expected)
      if (signal.aborted) throw cancelled()
      if (isExpired(failure) && (options.method ?? 'GET') === 'GET') {
        if (verification === version) await recover()
        try {
          return await attempt()
        } catch (retryError) {
          if (
            isExpired(retryError) ||
            (retryError instanceof ApiError && retryError.info.status === 403)
          )
            void recheck()
          throw retryError
        }
      }
      if ((failure instanceof ApiError && failure.info.status === 403) || isExpired(failure)) {
        // An owner can still be authorized for read-only access after an operational rejection.
        void recheck(isExpired(failure))
      }
      throw failure
    }
  }

  async function request<Result>(path: string, options?: ApiRequestOptions) {
    if (/^\/auth(?:\/|$)/.test(path)) throw cancelled()
    return scopedRequest<Result>(path, options)
  }

  async function login(credentials: LoginInput) {
    const expected = advance()
    await lock(async () => {
      checkEpoch(expected)
      observedSignal = await readSignal()
      const identity = await apiRequest<Identity>('/auth/login', {
        method: 'POST',
        data: credentials,
      })
      await clearRotation()
      await announceSession('signed-in', observe)
      await accept(identity, expected)
    })
  }

  async function logout(kind: 'current' | 'all' = 'current') {
    if (state.status === 'signing-out') return
    const identity = state.status === 'authenticated' ? state.identity : undefined
    const expectedSignal =
      identity || kind === 'all' ? Promise.resolve(verifiedSignal) : readSignal()
    const expected = advance()
    publish({ status: 'signing-out' })
    await lock(async () => {
      try {
        checkEpoch(expected)
        if ((await readSignal()) !== (await expectedSignal)) throw cancelled()
        if (kind === 'all') {
          const verified = await verify(true)
          if (identity && !sameScope(identity, verified)) throw cancelled()
          await apiRequest('/auth/logout-all', { method: 'POST' })
        } else {
          await apiRequest('/auth/logout', { method: 'POST' })
        }
        await clearRotation()
        await announceSession('signed-out', observe)
        checkEpoch(expected)
        publish({ status: 'guest', notice: kind === 'all' ? 'allSignedOut' : 'signedOut' })
      } catch (failure) {
        if (expected !== epoch) return
        const error = normalizeApiError(failure)
        if (error.kind === 'cancelled') void restore()
        else if (isExpired(error)) publish({ status: 'guest', notice: 'expired' })
        else publish({ status: 'unavailable', error, logout: kind })
      }
    })
  }

  async function changePassword(data: PasswordInput) {
    if (state.status !== 'authenticated') throw cancelled()
    const { identity } = state
    const expected = epoch
    await lock(async () => {
      const currentSignal = await readSignal()
      checkEpoch(expected)
      if (currentSignal !== verifiedSignal) {
        void restore()
        throw cancelled()
      }
      const verified = await verify(true)
      if (!sameScope(identity, verified)) {
        await accept(verified, expected)
        throw cancelled()
      }
      await apiRequest('/auth/password', { method: 'PUT', data })
      await clearRotation()
      await announceSession('signed-out', observe)
      checkEpoch(expected)
      advance()
      publish({ status: 'guest', notice: 'passwordChanged' })
    }).catch((failure: unknown) => {
      if (isExpired(failure)) inaccessible(normalizeApiError(failure), expected, true)
      else if (isCoverageError(failure)) inaccessible(normalizeApiError(failure), expected, false)
      throw failure
    })
  }

  async function updateProfile(data: ProfileInput) {
    if (state.status !== 'authenticated') throw cancelled()
    const { identity } = state
    const expected = epoch
    const signal = requests.signal
    try {
      return await lock(async () => {
        checkEpoch(expected)
        if ((await readSignal()) !== verifiedSignal) {
          void restore()
          throw cancelled()
        }
        const updated = await apiRequest<Identity>('/auth/me', { method: 'PATCH', data, signal })
        const currentSignal = await readSignal()
        checkEpoch(expected)
        if (currentSignal !== verifiedSignal || !sameScope(identity, updated)) {
          void restore()
          throw cancelled()
        }
        return accept(updated, expected)
      })
    } catch (failure) {
      checkEpoch(expected)
      if (isExpired(failure)) void recheck(true)
      throw failure
    }
  }

  async function receive(change: string) {
    if (change !== (await readSignal()) || change === observedSignal) return
    observedSignal = change
    if (change.startsWith('signed-out:')) {
      advance()
      publish({ status: 'guest', notice: 'signedOut' })
    } else if (change.startsWith('signed-in:')) void restore()
  }

  return {
    snapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    restore,
    recheck,
    request,
    login,
    logout,
    changePassword,
    updateProfile,
    sendEmailCode(data: EmailChangeStart, signal: AbortSignal) {
      return scopedRequest<EmailChangeSent>('/auth/me/email-verification', {
        method: 'POST',
        data,
        signal,
      })
    },
    verifyEmailCode(data: EmailChangeCode, signal: AbortSignal) {
      return scopedRequest<EmailChangeVerified>('/auth/me/email-verification/verify', {
        method: 'POST',
        data,
        signal,
      })
    },
    cancelEmailCode(challenge_id: string) {
      return scopedRequest<void>('/auth/me/email-verification', {
        method: 'DELETE',
        data: { challenge_id },
      })
    },
    receive,
  }
}
