import { describe, expect, it, vi } from 'vitest'
import { getToken, setToken } from '@/auth/token'
import { Failure, fakeApi } from '@/test/server'
import { ApiError, api, errorText, toApiError, unwrap } from './client'

describe('client', () => {
  it('envia o token e devolve os dados', async () => {
    setToken('abc')
    const calls = fakeApi({ 'GET /regions': [] })
    await expect(unwrap(api.GET('/api/v1/regions'))).resolves.toEqual([])
    expect(calls[0].headers.get('Authorization')).toBe('Bearer abc')
  })

  it('401 encerra a sessão', async () => {
    setToken('vencido')
    fakeApi({ 'GET /regions': new Failure(401, 'unauthorized', 'Sessão vencida') })
    await expect(unwrap(api.GET('/api/v1/regions'))).rejects.toMatchObject({ status: 401, code: 'unauthorized' })
    expect(getToken()).toBeNull()
  })

  it('outros erros mantêm a sessão', async () => {
    setToken('abc')
    fakeApi({ 'GET /regions': new Failure(409, 'conflict', 'Conflito') })
    await expect(unwrap(api.GET('/api/v1/regions'))).rejects.toThrow('Conflito')
    expect(getToken()).toBe('abc')
  })

  it('falha de rede vira uma mensagem compreensível', async () => {
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('Failed to fetch')))
    await expect(unwrap(api.GET('/api/v1/regions'))).rejects.toMatchObject({ code: 'network_error' })
  })

  it('erro sem o formato da API, como o de um proxy, não quebra', () => {
    expect(toApiError(502, '<html>Bad Gateway</html>').message).toBe('O servidor respondeu com erro 502')
  })

  it('mostra os campos recusados', () => {
    const error = new ApiError(422, 'validation_error', 'Dados inválidos', [
      { field: 'body.hours', message: 'deve ser no máximo 72' },
    ])
    expect(errorText(error)).toBe('Dados inválidos (hours: deve ser no máximo 72)')
  })
})
