import createClient from 'openapi-fetch'
import { getToken, setToken } from '@/auth/token'
import type { paths } from './schema'

export const API_BASE = '/api/v1'

/** Único erro que as telas conhecem, qualquer que seja a origem: API, rede ou proxy. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: { field: string; message: string }[] = [],
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

// O Request é criado aqui, e não na importação, para os testes poderem trocar o fetch.
export const api = createClient<paths>({
  baseUrl: typeof window === 'undefined' ? '' : window.location.origin,
  fetch: (request) => globalThis.fetch(request),
})

api.use({
  onRequest({ request }) {
    const token = getToken()
    if (token) request.headers.set('Authorization', `Bearer ${token}`)
    return request
  },
  onResponse({ request, response }) {
    // Sessão vencida: volta ao login. No próprio login, 401 é só senha errada.
    if (response.status === 401 && !request.url.endsWith('/auth/login')) setToken(null)
    return undefined
  },
})

type Result<T> = { data?: T; error?: unknown; response: Response }

/** Devolve os dados ou lança ApiError. */
export async function unwrap<T>(call: Promise<Result<T>>): Promise<T> {
  let result: Result<T>
  try {
    result = await call
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause
    if (cause instanceof SyntaxError) throw new ApiError(0, 'invalid_response', 'Resposta inesperada do servidor')
    throw new ApiError(0, 'network_error', 'Sem conexão com o servidor. Verifique se a API está no ar')
  }
  if (!result.response.ok) throw toApiError(result.response.status, result.error)
  return result.data as T
}

export function toApiError(status: number, body: unknown): ApiError {
  if (typeof body === 'object' && body !== null && 'error' in body) {
    const { code, message, details } = body.error as Partial<ApiError>
    if (typeof message === 'string') return new ApiError(status, code ?? 'error', message, details ?? [])
  }
  return new ApiError(status, 'http_error', `O servidor respondeu com erro ${status}`)
}

export function errorText(error: unknown): string {
  if (!(error instanceof Error)) return 'Erro inesperado'
  if (error instanceof ApiError && error.details.length > 0) {
    const fields = error.details.map((item) => `${item.field.replace(/^(body|query)\./, '')}: ${item.message}`)
    return `${error.message} (${fields.join('; ')})`
  }
  return error.message
}
