import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { canAccess, safeDestination } from '@/features/auth/contracts'
import { announceSession, readSignal } from '@/features/auth/coordination'
import { loginSchema, passwordSchema } from '@/features/auth/schemas'
import { createSession } from '@/features/auth/session'
import { writeMarker } from '@/features/auth/session-storage'
import { fixtureIdentity, problem } from '../fixtures/auth'
import { server } from './setup'

const base = 'http://localhost:5173/api/v1'
const admin = fixtureIdentity()
const rejected = (status = 401, code = 'AUTHENTICATION_REQUIRED') =>
  HttpResponse.json(problem(code), { status })

const markers = vi.hoisted(() => new Map<string, string>())
vi.mock('@/features/auth/session-storage', () => ({
  readMarker: async (key: string) => markers.get(key) ?? null,
  writeMarker: vi.fn(async (key: string, value: string | null) => {
    if (value === null) markers.delete(key)
    else markers.set(key, value)
    return true
  }),
}))

beforeEach(() => {
  markers.clear()
  vi.stubGlobal('navigator', {
    locks: {
      request: async (_key: string, _options: unknown, work: () => Promise<unknown>) => work(),
    },
  })
})

describe('session coordination', () => {
  test('profile updates use backend identity without changing the account scope or retrying a denial', async () => {
    let updates = 0
    const values = {
      full_name: 'New name',
      username: 'new-name',
      email: 'new@example.com',
      current_password: ' exact password ',
    }
    const updated = {
      ...admin,
      full_name: values.full_name,
      username: values.username,
      email: values.email,
    }
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
      http.patch(`${base}/auth/me`, async ({ request }) => {
        expect(await request.json()).toEqual(values)
        return ++updates === 1
          ? rejected(403, 'INCORRECT_CURRENT_PASSWORD')
          : HttpResponse.json(updated)
      }),
    )
    const session = createSession()
    await session.restore()
    await expect(session.updateProfile(values)).rejects.toMatchObject({
      info: { code: 'INCORRECT_CURRENT_PASSWORD' },
    })
    expect(session.snapshot()).toMatchObject({ identity: admin })
    await expect(session.updateProfile(values)).resolves.toEqual(updated)
    expect(session.snapshot()).toMatchObject({ identity: updated })
    expect(updates).toBe(2)
  })

  test('a late profile response cannot restore a signed-out account', async () => {
    let start = () => {}
    let release = () => {}
    const submitted = new Promise<void>((resolve) => {
      start = resolve
    })
    const pending = new Promise<void>((resolve) => {
      release = resolve
    })
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
      http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
      http.patch(`${base}/auth/me`, async () => {
        start()
        await pending
        return HttpResponse.json({ ...admin, username: 'altered' })
      }),
    )
    const session = createSession()
    await session.restore()
    const request = expect(
      session.updateProfile({
        full_name: 'New',
        username: 'altered',
        email: 'new@example.com',
        current_password: 'test password',
      }),
    ).rejects.toMatchObject({ kind: 'cancelled' })
    await submitted
    await session.logout()
    release()
    await request
    expect(session.snapshot().status).toBe('guest')
  })
  test('restores authoritative identity and shares one refresh between concurrent GETs', async () => {
    let valid = true
    let refreshes = 0
    let requests = 0
    server.use(
      http.get(`${base}/auth/me`, () => (valid ? HttpResponse.json(admin) : rejected())),
      http.post(`${base}/auth/refresh`, () => {
        refreshes++
        valid = true
        return HttpResponse.json(admin)
      }),
      http.get(`${base}/resource`, () => {
        requests++
        return valid ? HttpResponse.json({ ok: true }) : rejected()
      }),
    )
    const session = createSession()
    expect(session.snapshot().status).toBe('checking')
    await session.restore()
    expect(refreshes).toBe(0)
    valid = false
    await expect(
      Promise.all([session.request('/resource'), session.request('/resource')]),
    ).resolves.toEqual([{ ok: true }, { ok: true }])
    expect(requests).toBe(4)
    expect(refreshes).toBe(1)
  })

  test('bounds replay and never refreshes a 403 or repeats a sensitive mutation', async () => {
    let eligible = false
    let refreshes = 0
    let reads = 0
    let writes = 0
    server.use(
      http.get(`${base}/auth/me`, () => (eligible ? rejected() : HttpResponse.json(admin))),
      http.post(`${base}/auth/refresh`, () => {
        refreshes++
        return HttpResponse.json(admin)
      }),
      http.get(`${base}/denied`, () => rejected(403, 'INSUFFICIENT_PERMISSIONS')),
      http.put(`${base}/resource`, () => {
        writes++
        return rejected()
      }),
      http.get(`${base}/resource`, () => {
        reads++
        return rejected()
      }),
    )
    const session = createSession()
    await session.restore()
    await expect(session.request('/denied')).rejects.toMatchObject({ info: { status: 403 } })
    await session.recheck()
    await expect(session.request('/resource', { method: 'PUT' })).rejects.toMatchObject({
      info: { status: 401 },
    })
    await session.recheck()
    expect(writes).toBe(1)
    expect(refreshes).toBe(0)
    eligible = true
    await expect(session.request('/resource')).rejects.toMatchObject({ info: { status: 401 } })
    await session.recheck()
    expect(reads).toBe(2)
    expect(refreshes).toBe(1)
  })

  test('distinguishes definitive revocation, coverage denial and temporary outage', async () => {
    let response = () => rejected(503, 'SERVICE_UNAVAILABLE')
    server.use(
      http.get(`${base}/auth/me`, () => response()),
      http.post(`${base}/auth/refresh`, () => rejected()),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot()).toMatchObject({
      status: 'unavailable',
      error: { info: { status: 503 } },
    })
    response = () => rejected(403, 'BRANCH_NOT_COVERED')
    await session.restore()
    expect(session.snapshot()).toMatchObject({
      status: 'restricted',
      error: { info: { status: 403 } },
    })
    response = () => rejected()
    await session.restore()
    expect(session.snapshot().status).toBe('guest')
  })

  test('does not rotate again after an ambiguous refresh response, including in a new tab', async () => {
    let refreshes = 0
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, () => {
        refreshes++
        return HttpResponse.error()
      }),
      http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot().status).toBe('unavailable')
    const newTab = createSession()
    await newTab.restore()
    expect(newTab.snapshot()).toMatchObject({
      status: 'unavailable',
      error: { messageKey: 'auth.refreshUncertain' },
    })
    expect(refreshes).toBe(1)
    await newTab.logout()
    expect(newTab.snapshot()).toMatchObject({ status: 'guest', notice: 'signedOut' })
  })

  test('invalidates in-flight reads and ignores old cross-tab session notifications', async () => {
    let complete = () => {}
    const pending = new Promise<void>((resolve) => {
      complete = resolve
    })
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
      http.get(`${base}/resource`, async () => {
        await pending
        return HttpResponse.json(admin)
      }),
      http.put(`${base}/auth/password`, () => new HttpResponse(null, { status: 204 })),
    )
    const session = createSession()
    await session.restore()
    const result = expect(session.request('/resource')).rejects.toMatchObject({ kind: 'cancelled' })
    await announceSession('signed-out')
    const change = await readSignal()
    if (!change) throw new Error('Expected a cross-tab sign-out marker')
    await session.receive(change)
    complete()
    await result
    expect(session.snapshot().status).toBe('guest')
    await session.restore()
    await session.receive('signed-out:stale')
    expect(session.snapshot().status).toBe('authenticated')
    await session.changePassword({
      current_password: 'old',
      new_password: 'new pass',
      password_confirmation: 'new pass',
    })
    expect(session.snapshot()).toMatchObject({ status: 'guest', notice: 'passwordChanged' })
  })

  test('keeps safe sign-in available when the browser has no cross-tab lock', async () => {
    vi.stubGlobal('navigator', {})
    let refreshes = 0
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, () => {
        refreshes++
        return rejected()
      }),
      http.post(`${base}/auth/login`, () => HttpResponse.json(admin)),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot().status).toBe('guest')
    await session.login({ username: 'admin', password: 'test' })
    expect(session.snapshot().status).toBe('authenticated')
    expect(refreshes).toBe(0)
  })

  test('does not rotate if the durable write cannot be confirmed', async () => {
    vi.mocked(writeMarker).mockResolvedValueOnce(false)
    const rotate = vi.fn(() => HttpResponse.json(admin))
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, rotate),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot().status).toBe('guest')
    expect(rotate).not.toHaveBeenCalled()
  })

  test('honors an ambiguous rotation left by the previous build', async () => {
    const legacyKey = 'loyaltysaas.session.v1:/api/v1:rotation'
    localStorage.setItem(legacyKey, 'pending')
    const rotate = vi.fn(() => HttpResponse.json(admin))
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, rotate),
      http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot()).toMatchObject({
      status: 'unavailable',
      error: { messageKey: 'auth.refreshUncertain' },
    })
    expect(rotate).not.toHaveBeenCalled()
    await session.logout()
    expect(localStorage.getItem(legacyKey)).toBeNull()
  })

  test('queues logout behind an active refresh and discards the obsolete identity', async () => {
    let queue = Promise.resolve()
    vi.stubGlobal('navigator', {
      locks: {
        request: <T>(_name: string, _options: unknown, work: () => Promise<T>) => {
          const result = queue.then(work)
          queue = result.then(
            () => {},
            () => {},
          )
          return result
        },
      },
    })
    let finish = () => {}
    let started = () => {}
    const pending = new Promise<void>((resolve) => {
      finish = resolve
    })
    const rotating = new Promise<void>((resolve) => {
      started = resolve
    })
    const events: string[] = []
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, async () => {
        started()
        await pending
        events.push('refresh')
        return HttpResponse.json(admin)
      }),
      http.post(`${base}/auth/logout`, () => {
        events.push('logout')
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const session = createSession()
    const observed: string[] = []
    const unsubscribe = session.subscribe(() => observed.push(session.snapshot().status))
    const restore = session.restore()
    await rotating
    const logout = session.logout()
    expect(session.snapshot().status).toBe('signing-out')
    finish()
    await Promise.all([restore, logout])
    unsubscribe()
    expect(events).toEqual(['refresh', 'logout'])
    expect(observed).toEqual(['signing-out', 'guest'])
    expect(session.snapshot()).toMatchObject({ status: 'guest', notice: 'signedOut' })
  })

  test('retries a failed session verification without rotating until expiry is confirmed', async () => {
    let identity = () => HttpResponse.error()
    const rotate = vi.fn(() => HttpResponse.json(admin))
    server.use(
      http.get(`${base}/auth/me`, () => identity()),
      http.post(`${base}/auth/refresh`, rotate),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot()).toMatchObject({ status: 'unavailable', error: { kind: 'network' } })
    identity = () => HttpResponse.json(admin)
    await session.restore()
    expect(rotate).not.toHaveBeenCalled()
    identity = () => rejected()
    await session.recheck(true)
    expect(rotate).toHaveBeenCalledOnce()
    expect(session.snapshot()).toMatchObject({ status: 'authenticated', identity: admin })
  })

  test('avoids accessing a new account with the old account’s cached identity', async () => {
    let identity = admin
    const resource = vi.fn(() => HttpResponse.json({ ok: true }))
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
      http.get(`${base}/resource`, resource),
    )
    const session = createSession()
    await session.restore()
    identity = fixtureIdentity('MERCHANT_OWNER', 'next-account')
    await announceSession('signed-in')
    await expect(session.request('/resource')).rejects.toMatchObject({ kind: 'cancelled' })
    expect(resource).not.toHaveBeenCalled()
    await vi.waitFor(() =>
      expect(session.snapshot()).toMatchObject({ status: 'authenticated', identity }),
    )
    await expect(session.request('/resource')).resolves.toEqual({ ok: true })
  })

  test('keeps protection in place after an ambiguous logout and allows explicit retry', async () => {
    let succeed = false
    const logout = vi.fn(() =>
      succeed ? new HttpResponse(null, { status: 204 }) : rejected(503, 'SERVICE_UNAVAILABLE'),
    )
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
      http.post(`${base}/auth/logout-all`, logout),
    )
    const session = createSession()
    await session.restore()
    await session.logout('all')
    expect(session.snapshot()).toMatchObject({ status: 'unavailable', logout: 'all' })
    await expect(session.request('/resource')).rejects.toMatchObject({ kind: 'cancelled' })
    expect(logout).toHaveBeenCalledOnce()
    succeed = true
    await session.logout('all')
    expect(logout).toHaveBeenCalledTimes(2)
    expect(session.snapshot()).toMatchObject({ status: 'guest', notice: 'allSignedOut' })
  })

  test.each(['logout', 'password'] as const)(
    'cancels %s when another tab has already switched accounts',
    async (action) => {
      let identity = admin
      const mutation = vi.fn(() => new HttpResponse(null, { status: 204 }))
      server.use(
        http.get(`${base}/auth/me`, () => HttpResponse.json(identity)),
        http.post(`${base}/auth/logout`, mutation),
        http.put(`${base}/auth/password`, mutation),
      )
      const session = createSession()
      await session.restore()
      identity = fixtureIdentity('EMPLOYEE', 'new-staff')
      await announceSession('signed-in')
      if (action === 'logout') await session.logout()
      else {
        await expect(
          session.changePassword({
            current_password: 'previous password',
            new_password: 'other password',
            password_confirmation: 'other password',
          }),
        ).rejects.toMatchObject({ kind: 'cancelled' })
      }
      expect(mutation).not.toHaveBeenCalled()
      await vi.waitFor(() =>
        expect(session.snapshot()).toMatchObject({ status: 'authenticated', identity }),
      )
    },
  )

  test('recognizes coverage lost during refresh and allows restoration once coverage returns', async () => {
    let valid = false
    let covered = false
    const employee = fixtureIdentity('EMPLOYEE')
    const refresh = vi.fn(() => {
      if (!covered) return rejected(403, 'SUBSCRIPTION_EXPIRED')
      valid = true
      return HttpResponse.json(employee)
    })
    server.use(
      http.get(`${base}/auth/me`, () => (valid ? HttpResponse.json(employee) : rejected())),
      http.post(`${base}/auth/refresh`, refresh),
    )
    const session = createSession()
    await session.restore()
    expect(session.snapshot()).toMatchObject({
      status: 'restricted',
      error: { info: { code: 'SUBSCRIPTION_EXPIRED' } },
    })
    covered = true
    await session.restore()
    expect(session.snapshot()).toMatchObject({ status: 'authenticated', identity: employee })
    expect(refresh).toHaveBeenCalledTimes(2)
  })

  test('clears identity if revocation wins the race with a password change', async () => {
    const passwordChange = vi.fn(() => rejected())
    server.use(
      http.get(`${base}/auth/me`, () => HttpResponse.json(admin)),
      http.put(`${base}/auth/password`, passwordChange),
    )
    const session = createSession()
    await session.restore()
    await expect(
      session.changePassword({
        current_password: 'old password',
        new_password: 'new password',
        password_confirmation: 'new password',
      }),
    ).rejects.toMatchObject({ info: { status: 401 } })
    expect(session.snapshot()).toMatchObject({ status: 'guest', notice: 'expired' })
    expect(passwordChange).toHaveBeenCalledOnce()
  })

  test('skips the refresh call if logout starts while the rotation marker is being committed', async () => {
    let finish = () => {}
    let entered = () => {}
    const writing = new Promise<void>((resolve) => {
      entered = resolve
    })
    vi.mocked(writeMarker).mockImplementationOnce(() => {
      entered()
      return new Promise<boolean>((resolve) => {
        finish = () => resolve(true)
      })
    })
    const refresh = vi.fn(() => HttpResponse.json(admin))
    server.use(
      http.get(`${base}/auth/me`, () => rejected()),
      http.post(`${base}/auth/refresh`, refresh),
      http.post(`${base}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    )
    const session = createSession()
    const restore = session.restore()
    await writing
    const logout = session.logout()
    finish()
    await Promise.all([restore, logout])
    expect(refresh).not.toHaveBeenCalled()
    expect(session.snapshot()).toMatchObject({ status: 'guest', notice: 'signedOut' })
  })
})

test('permission, role, account status, and tenant scope are explicit', () => {
  const identity = { ...fixtureIdentity('EMPLOYEE'), permissions: ['customers.view'] }
  const rule = {
    roles: ['EMPLOYEE'] as const,
    permissions: ['customers.view'],
    merchantId: 'fixture-merchant',
    branchId: 'fixture-branch',
  }
  expect(canAccess(identity, rule)).toBe(true)
  expect(canAccess({ ...identity, is_active: false }, rule)).toBe(false)
  expect(canAccess({ ...identity, permissions: undefined }, rule)).toBe(false)
  expect(canAccess(identity, { ...rule, branchId: 'other' })).toBe(false)
  expect(canAccess(identity, { ...rule, merchantId: 'other' })).toBe(false)
  expect(canAccess(admin, rule)).toBe(false)
  expect(canAccess(admin, {})).toBe(true)
})

test('only known internal routes for the authenticated role can be returned to', () => {
  expect(safeDestination('/employee/account', 'EMPLOYEE')).toBe('/employee/account')
  for (const value of [
    null,
    '/admin',
    '/employee/account?redirect=x',
    '//other.test',
    '/%2Fother.test',
    'https://other.test',
    '/\\other.test',
  ]) {
    expect(safeDestination(value, 'EMPLOYEE')).toBe('/employee')
  }
})

test('validation preserves password whitespace and counts Unicode code points', () => {
  const raw = { username: ' Staff ', password: ' pass ' }
  expect(loginSchema.parse(raw)).toEqual(raw)
  expect(loginSchema.safeParse({ username: ' ', password: 'a' }).success).toBe(false)
  expect(loginSchema.safeParse({ username: 'a', password: '🔒'.repeat(1024) }).success).toBe(true)
  expect(loginSchema.safeParse({ username: 'a', password: '🔒'.repeat(1025) }).success).toBe(false)
  const values = {
    current_password: 'old',
    new_password: ' 🔒🔒🔒🔒🔒🔒 ',
    password_confirmation: ' 🔒🔒🔒🔒🔒🔒 ',
  }
  expect(passwordSchema.parse(values)).toEqual(values)
  expect(passwordSchema.safeParse({ ...values, password_confirmation: 'different' }).success).toBe(
    false,
  )
  expect(
    passwordSchema.safeParse({ ...values, current_password: values.new_password }).success,
  ).toBe(false)
})
