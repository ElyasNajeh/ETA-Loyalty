import { http, HttpResponse } from 'msw'
import { AxiosError, CanceledError } from 'axios'
import { expect, expectTypeOf, test, vi } from 'vitest'
import { apiRequest } from '@/lib/api/client'
import { apiBase, apiResourceUrl, resolveApiBase } from '@/lib/api/config'
import { ApiError, normalizeApiError, retryAt } from '@/lib/api/errors'
import type { components, paths } from '@/lib/api/generated'
import { readPagination, withListCriteria } from '@/lib/api/list-state'
import { accountQueryKey, clearAccountQueries, makeQueryClient } from '@/lib/api/query'
import { mapFieldErrors } from '@/lib/forms'
import { server } from './setup'

const path = '/public/wallet/capabilities'
const endpoint = 'http://localhost:5173/api/v1' + path
type Capability =
  paths['/api/v1/public/wallet/capabilities']['get']['responses'][200]['content']['application/json']
type MerchantCreate = components['schemas']['MerchantCreate']
const payload: Capability = {
  apple_available: false,
  google_available: false,
  google_supports_text_and_label_colors: false,
}

test('generated contracts include the bilingual fields and original backend operation', async () => {
  expectTypeOf<MerchantCreate['name_ar']>().toEqualTypeOf<string>()
  expectTypeOf<MerchantCreate['business_type_en']>().toEqualTypeOf<string>()
  expectTypeOf<MerchantCreate['description_ar']>().toEqualTypeOf<string | null | undefined>()
  server.use(http.get(endpoint, () => HttpResponse.json(payload)))
  expect(apiBase).toBe('/api/v1')
  await expect(apiRequest<Capability>(path)).resolves.toEqual(payload)
})

test('trusted API configuration rejects URL confusion and validates the API prefix', async () => {
  expect(apiResourceUrl('/my/merchant/logo')).toBe('/api/v1/my/merchant/logo')
  expect(resolveApiBase('https://service.example/api/v1/')).toBe('https://service.example/api/v1')
  expect(resolveApiBase('http://127.0.0.1:8000/api/v1', true)).toBe('http://127.0.0.1:8000/api/v1')
  for (const url of [
    '//other.example/api/v1',
    'https://one@other.example/api/v1',
    'http://service.example/api/v1',
    'https://service.example/api/v1?x=1',
    'https://service.example/other',
  ]) {
    expect(() => resolveApiBase(url)).toThrow()
  }
  for (const url of ['//other.example', '/%2e%2e/private', '/../logout', '/foo\\bar']) {
    await expect(apiRequest(url)).rejects.toThrow('Invalid API path')
  }
})

test('machine-readable errors map to known fields without forwarding backend detail', async () => {
  server.use(
    http.get(endpoint, () =>
      HttpResponse.json(
        {
          code: 'VALIDATION_ERROR',
          message: 'untrusted text',
          detail: 'private detail',
          request_id: 'a1b2c3d412345678',
          field_errors: [
            {
              field: 'first_branch.name_ar',
              code: 'translation_required',
              message: 'raw backend value',
            },
            { field: '__proto__.inner', code: 'missing' },
            { field: 'hidden', code: 'missing' },
          ],
        },
        { status: 422 },
      ),
    ),
  )
  try {
    await apiRequest(path)
    throw new Error('Expected API rejection')
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError)
    if (!(error instanceof ApiError)) throw error
    expect(error).toMatchObject({
      messageKey: 'api.validation',
      info: { code: 'VALIDATION_ERROR', status: 422, requestId: 'a1b2c3d412345678' },
    })
    expect(error.info.fields).toHaveLength(2)
    expect(JSON.stringify(error)).not.toMatch(/private|untrusted|raw backend/)
    const setError = vi.fn()
    expect(
      mapFieldErrors<{ first_branch: { name_ar: string } }>(
        error,
        ['first_branch.name_ar'],
        setError,
      ),
    ).toBe(1)
    expect(setError).toHaveBeenCalledWith(
      'first_branch.name_ar',
      { type: 'server', message: 'validation.translationRequired' },
      { shouldFocus: true },
    )
  }
})

test('permission and rate-limit errors use stable status and Retry-After', async () => {
  server.use(
    http.get(endpoint, () => HttpResponse.json({ code: 'SUBSCRIPTION_REQUIRED' }, { status: 403 })),
  )
  await expect(apiRequest(path)).rejects.toMatchObject({ messageKey: 'api.subscription' })
  server.use(
    http.get(
      endpoint,
      () => new HttpResponse(null, { status: 429, headers: { 'Retry-After': '8' } }),
    ),
  )
  await expect(apiRequest(path)).rejects.toMatchObject({
    messageKey: 'api.rateLimit',
    info: { retryAt: expect.any(Number) },
  })
  expect(retryAt('8', 1000)).toBe(9000)
  expect(retryAt('Thu, 01 Jan 1970 00:00:10 GMT', 1000)).toBe(10_000)
  expect(retryAt('invalid')).toBeUndefined()
})

test('transport errors and cancellations discard underlying exception text', () => {
  for (const [failure, kind] of [
    [new AxiosError('private network details', 'ERR_NETWORK'), 'network'],
    [new AxiosError('private timeout details', 'ECONNABORTED'), 'timeout'],
    [new CanceledError('private cancellation details'), 'cancelled'],
    [new Error('private exception details'), 'unknown'],
  ] as const) {
    const error = normalizeApiError(failure)
    expect(error.kind).toBe(kind)
    expect(error.message).not.toContain('private')
  }
})

test('obsolete queries cancel their HTTP request and account changes clear cached data', async () => {
  const started = Promise.withResolvers<void>()
  const aborted = Promise.withResolvers<void>()
  server.use(
    http.get(endpoint, async ({ request }) => {
      request.signal.addEventListener('abort', () => aborted.resolve(), { once: true })
      started.resolve()
      await aborted.promise
      return HttpResponse.json(payload)
    }),
  )
  const query = makeQueryClient()
  const prefix = accountQueryKey({
    userId: 'account-1',
    merchantId: 'merchant-1',
    branchId: 'branch-1',
  })
  const key = [...prefix, 'capabilities']
  query.setQueryData([...prefix, 'private'], 'existing')
  const completion = query.fetchQuery({
    queryKey: key,
    queryFn: ({ signal }) => apiRequest(path, { signal }),
  })
  const settled = completion.catch((error: unknown) => error)
  await started.promise
  await clearAccountQueries(query)
  await aborted.promise
  expect(await settled).toBeInstanceOf(Error)
  expect(query.getQueryCache().getAll()).toEqual([])
  expect(prefix).not.toEqual(accountQueryKey({ userId: 'account-2' }))
})

test('list URLs reject invalid pagination and reset the page on changed criteria', () => {
  expect(readPagination(new URLSearchParams('page=2&page_size=50'))).toEqual({
    pageIndex: 1,
    pageSize: 50,
  })
  expect(readPagination(new URLSearchParams('page=Infinity&page_size=99'), 25)).toEqual({
    pageIndex: 0,
    pageSize: 20,
  })
  const search = new URLSearchParams('page=4&sort_by=created_at&search=old')
  expect(withListCriteria(search, { search: 'new' }).toString()).toBe(
    'sort_by=created_at&search=new',
  )
  expect(withListCriteria(search, { search: 'old' }).get('page')).toBe('4')
})
