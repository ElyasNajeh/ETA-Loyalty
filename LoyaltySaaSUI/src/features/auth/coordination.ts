import { apiBase } from '@/lib/api/config'
import { readMarker, writeMarker } from './session-storage'

const namespace = `loyaltysaas.session.v1:${apiBase}`
const sessionChangeKey = `${namespace}:change`
const rotationKey = `${namespace}:rotation`

function readLegacyMarker(key: string) {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeLegacyMarker(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    /* Local storage can be disabled independently of IndexedDB. */
  }
}

export async function readSignal() {
  const current = await readMarker(sessionChangeKey)
  const legacy = readLegacyMarker(sessionChangeKey)
  // An already-open tab can still publish the previous build's storage marker.
  return legacy && (!current || Number(legacy.split(':')[1]) > Number(current.split(':')[1]))
    ? legacy
    : (current ?? null)
}

export async function announceSession(
  kind: 'signed-in' | 'signed-out',
  observe?: (change: string) => void,
) {
  const value = `${kind}:${Date.now()}:${Math.random()}`
  await writeMarker(sessionChangeKey, value)
  observe?.(value)
  writeLegacyMarker(sessionChangeKey, value)
  const channel = openChannel()
  channel?.postMessage(value)
  channel?.close()
}

function openChannel() {
  try {
    return new BroadcastChannel(namespace)
  } catch {
    return undefined
  }
}

export function listenForSessionChanges(receive: (signal: string) => void) {
  const channel = openChannel()
  const storage = (event: StorageEvent) => {
    if (event.key === sessionChangeKey && event.newValue) receive(event.newValue)
  }
  if (channel)
    channel.onmessage = (event: MessageEvent<unknown>) => {
      if (typeof event.data === 'string') receive(event.data)
    }
  window.addEventListener('storage', storage)
  return () => {
    window.removeEventListener('storage', storage)
    channel?.close()
  }
}

export async function clearRotation() {
  await writeMarker(rotationKey, null)
  writeLegacyMarker(rotationKey, null)
}

export async function startRotation() {
  if (!navigator.locks) return 'unavailable'
  const pending = await readMarker(rotationKey)
  if (pending || readLegacyMarker(rotationKey)) return 'uncertain'
  if (pending === undefined || !(await writeMarker(rotationKey, 'pending'))) return 'unavailable'
  writeLegacyMarker(rotationKey, 'pending')
  return 'started'
}

export function makeCookieLock() {
  let local = Promise.resolve()
  return async function withLock<Value>(work: () => Promise<Value>, mode: LockMode = 'exclusive') {
    if (navigator.locks) return await navigator.locks.request(namespace, { mode }, work)
    const result = local.then(work)
    if (mode === 'exclusive')
      local = result.then(
        () => {},
        () => {},
      )
    return result
  }
}
