export function resolveApiBase(value = '/api/v1', allowLoopbackHttp = false): string {
  if (value === '/api/v1' || value === '/api/v1/') return '/api/v1'
  if (!/^https?:\/\//i.test(value) || /[\\\s]/u.test(value)) {
    throw new Error('VITE_API_URL must be a same-origin API path or a trusted HTTPS URL')
  }
  const url = new URL(value)
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  if (
    (url.protocol !== 'https:' && !(allowLoopbackHttp && loopback && url.protocol === 'http:')) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    !['/api/v1', '/api/v1/'].includes(url.pathname)
  ) {
    throw new Error('Invalid API origin or /api/v1 path')
  }
  return `${url.origin}/api/v1`
}

export function isApiPath(path: string) {
  return (
    /^\/(?!\/)[a-zA-Z0-9/_%.~-]+$/u.test(path) &&
    !path.split('/').some((segment) => segment === '.' || segment === '..') &&
    !/%(?:2e|2f|5c|25)/i.test(path)
  )
}

export const apiBase = resolveApiBase(import.meta.env.VITE_API_URL, import.meta.env.DEV)

export function apiResourceUrl(path: string) {
  if (!isApiPath(path)) throw new Error('Invalid API resource path')
  return apiBase + path
}
