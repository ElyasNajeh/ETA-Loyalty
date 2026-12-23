import { beforeEach, expect, test, vi } from 'vitest'

function browserStorage() {
  const store = {
    get: vi.fn(() => read),
    put: vi.fn(),
    delete: vi.fn(),
  }
  const transaction = { objectStore: vi.fn(() => store), oncomplete() {}, onabort() {} }
  const db = {
    createObjectStore: vi.fn(),
    transaction: vi.fn(() => transaction),
    close: vi.fn(),
    onversionchange() {},
  }
  const read: { result: unknown; onsuccess(): void; onerror(): void } = {
    result: undefined,
    onsuccess() {},
    onerror() {},
  }
  const openRequest = {
    result: db,
    onupgradeneeded() {},
    onsuccess() {},
    onblocked() {},
    onerror() {},
  }
  const open = vi.fn(() => openRequest)
  vi.stubGlobal('indexedDB', { open })
  return { openRequest, db, read, store, transaction, open }
}

beforeEach(() => vi.resetModules())

test('rotation markers resolve only after a strict transaction commits', async () => {
  const { openRequest, db, read, store, transaction, open } = browserStorage()
  const { readMarker, writeMarker } = await import('@/features/auth/session-storage')
  let result: boolean | undefined
  const write = writeMarker('rotation', 'pending').then((saved) => {
    result = saved
  })
  openRequest.onupgradeneeded()
  openRequest.onsuccess()
  await vi.waitFor(() => expect(store.put).toHaveBeenCalledWith('pending', 'rotation'))
  expect(result).toBeUndefined()
  expect(db.createObjectStore).toHaveBeenCalledWith('markers')
  expect(db.transaction).toHaveBeenCalledWith('markers', 'readwrite', { durability: 'strict' })
  transaction.oncomplete()
  await write
  expect(result).toBe(true)
  const readPending = readMarker('rotation')
  await vi.waitFor(() => expect(store.get).toHaveBeenCalledWith('rotation'))
  expect(open).toHaveBeenCalledOnce()
  read.result = 'pending'
  read.onsuccess()
  await expect(readPending).resolves.toBe('pending')
  db.onversionchange()
  expect(db.close).toHaveBeenCalledOnce()
})

test('an aborted delete or a failed marker read distinguishes failure from an empty marker', async () => {
  const { openRequest, read, store, transaction } = browserStorage()
  const { readMarker, writeMarker } = await import('@/features/auth/session-storage')
  const clearing = writeMarker('rotation', null)
  openRequest.onsuccess()
  await vi.waitFor(() => expect(store.delete).toHaveBeenCalledWith('rotation'))
  transaction.onabort()
  await expect(clearing).resolves.toBe(false)
  const reading = readMarker('rotation')
  await vi.waitFor(() => expect(store.get).toHaveBeenCalledOnce())
  read.onerror()
  await expect(reading).resolves.toBeUndefined()
  const empty = readMarker('rotation')
  await vi.waitFor(() => expect(store.get).toHaveBeenCalledTimes(2))
  read.onsuccess()
  await expect(empty).resolves.toBeNull()
})

test('a blocked open leaves renewal unavailable and closes a late connection', async () => {
  const { openRequest, db } = browserStorage()
  const { readMarker, writeMarker } = await import('@/features/auth/session-storage')
  const reading = readMarker('rotation')
  openRequest.onblocked()
  await expect(reading).resolves.toBeUndefined()
  await expect(writeMarker('rotation', 'pending')).resolves.toBe(false)
  openRequest.onsuccess()
  expect(db.close).toHaveBeenCalledOnce()
})
