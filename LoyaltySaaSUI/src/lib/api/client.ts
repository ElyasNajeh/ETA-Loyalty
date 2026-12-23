import axios from 'axios'
import { apiBase, isApiPath } from './config'
import { normalizeApiError } from './errors'

const client = axios.create({
  baseURL: apiBase,
  withCredentials: true,
  withXSRFToken: false,
  timeout: 15_000,
})

export interface ApiRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  data?: unknown
  params?: Record<string, string | number | boolean | undefined>
  signal?: AbortSignal
  responseType?: 'json' | 'blob'
}

export async function apiRequest<Result>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<Result> {
  if (!isApiPath(path)) throw new Error('Invalid API path')
  try {
    const response = await client.request<Result>({
      url: path,
      method: options.method ?? 'GET',
      data: options.data,
      params: options.params,
      signal: options.signal,
      responseType: options.responseType,
    })
    return response.data
  } catch (error) {
    throw normalizeApiError(error)
  }
}
