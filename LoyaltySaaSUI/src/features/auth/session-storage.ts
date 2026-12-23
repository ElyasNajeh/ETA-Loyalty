// Store only rotation and account-change markers, shared by tabs on this origin.
let connection: Promise<IDBDatabase | undefined> | undefined

function openStorage() {
  connection ??= new Promise<IDBDatabase | undefined>((resolve) => {
    try {
      const request = indexedDB.open('loyaltysaas-session', 1)
      request.onupgradeneeded = () => request.result.createObjectStore('markers')
      request.onerror = () => resolve(undefined)
      request.onblocked = () => {
        request.onsuccess = () => request.result.close()
        resolve(undefined)
      }
      request.onsuccess = () => {
        const db = request.result
        db.onversionchange = () => {
          db.close()
          connection = undefined
        }
        resolve(db)
      }
    } catch {
      resolve(undefined)
    }
  })
  return connection
}

export async function readMarker(key: string): Promise<string | null | undefined> {
  const db = await openStorage()
  if (!db) return undefined
  return new Promise((resolve) => {
    try {
      const request = db.transaction('markers').objectStore('markers').get(key)
      request.onerror = () => resolve(undefined)
      request.onsuccess = () => {
        const value: unknown = request.result
        resolve(typeof value === 'string' ? value : null)
      }
    } catch {
      resolve(undefined)
    }
  })
}

export async function writeMarker(key: string, value: string | null): Promise<boolean> {
  const db = await openStorage()
  if (!db) return false
  return new Promise((resolve) => {
    try {
      const transaction = db.transaction('markers', 'readwrite', { durability: 'strict' })
      transaction.oncomplete = () => resolve(true)
      transaction.onabort = () => resolve(false)
      const store = transaction.objectStore('markers')
      if (value === null) store.delete(key)
      else store.put(value, key)
    } catch {
      resolve(false)
    }
  })
}
