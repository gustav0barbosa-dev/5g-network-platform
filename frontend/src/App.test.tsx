import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import App from './App'
import { getToken, setToken } from './auth/token'
import { Failure, OPERATOR, OVERVIEW, READER, analysis, fakeApi, incident, session } from './test/server'

const base = {
  'GET /auth/me': OPERATOR,
  'GET /analyses': [analysis('a1', '2026-02-02T12:00:00Z')],
  'GET /simulation-sessions': [],
  'GET /overview': OVERVIEW,
  'GET /incidents': [],
  'GET /incidents/inc': incident(),
}

const open = (path: string) => {
  window.history.replaceState(null, '', path)
  render(<App />)
}

describe('sessão', () => {
  it('pede login, e a senha errada mostra o motivo', async () => {
    fakeApi({ 'POST /auth/login': new Failure(401, 'invalid_credentials', 'Usuário ou senha inválidos') })
    open('/')
    await userEvent.type(screen.getByLabelText(/Usuário/), 'ana')
    await userEvent.type(screen.getByLabelText(/Senha/), 'errada')
    await userEvent.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Usuário ou senha inválidos')
    expect(getToken()).toBeNull()
  })

  it('entra, mostra a visão geral e sai', async () => {
    const calls = fakeApi({
      ...base,
      'POST /auth/login': { access_token: 'abc', token_type: 'bearer', expires_in: 60 },
    })
    open('/')
    await userEvent.type(screen.getByLabelText(/Usuário/), 'ana')
    await userEvent.type(screen.getByLabelText(/Senha/), 's&nha=1')
    await userEvent.click(screen.getByRole('button', { name: 'Entrar' }))
    expect(await screen.findByRole('group', { name: 'Incidentes ativos' })).toHaveTextContent('2')
    const login = calls.find((call) => call.path === '/auth/login')
    expect(login?.headers.get('Content-Type')).toContain('application/x-www-form-urlencoded')
    expect(new URLSearchParams(login?.body).get('password')).toBe('s&nha=1')

    await userEvent.click(screen.getByRole('button', { name: 'Sair' }))
    expect(await screen.findByRole('button', { name: 'Entrar' })).toBeInTheDocument()
  })
})

describe('com a sessão aberta', () => {
  beforeEach(() => setToken('abc'))

  it('uma falha mostra o erro e permite tentar de novo', async () => {
    let working = false
    fakeApi({
      ...base,
      'GET /overview': () => (working ? OVERVIEW : new Failure(422, 'invalid', 'Consulta recusada')),
    })
    open('/')
    expect(await screen.findByText('Consulta recusada')).toBeInTheDocument()
    working = true
    await userEvent.click(screen.getByRole('button', { name: 'Tentar de novo' }))
    expect(await screen.findByRole('group', { name: 'Incidentes ativos' })).toBeInTheDocument()
  })

  it('a simulação ao vivo sem alertas não mostra a análise anterior', async () => {
    const calls = fakeApi({ ...base, 'GET /simulation-sessions': [session()] })
    open('/')
    expect(await screen.findByText('Simulação ao vivo “Demo”')).toBeInTheDocument()
    expect(await screen.findByText('Nenhum incidente aberto')).toBeInTheDocument()
    expect(calls.some((call) => call.path === '/incidents')).toBe(false)
  })

  it('a análise escolhida vale mais que a mais recente', async () => {
    const calls = fakeApi({
      ...base,
      'GET /analyses': [analysis('a2', '2026-02-05T12:00:00Z'), analysis('a1', '2026-02-02T12:00:00Z')],
    })
    open('/')
    await userEvent.click(await screen.findByRole('combobox', { name: 'Análise' }))
    await userEvent.click(screen.getByRole('option', { name: /02\/02\/2026/ }))
    await waitFor(() =>
      expect(calls.filter((call) => call.path === '/overview').at(-1)?.query.get('analysis_run_id')).toBe('a1'),
    )
  })

  it('um incidente novo pelos eventos avisa e atualiza a tela', async () => {
    const data = JSON.stringify({ id: 'inc', cell_code: 'CELL-9', classification: 'congestion', is_new: true })
    const calls = fakeApi({
      ...base,
      'GET /events': () =>
        new Response(
          new ReadableStream({
            start(controller) {
              const text = `event: ready\ndata: {}\n\nevent: incident\ndata: ${data}\n\n`
              setTimeout(() => controller.enqueue(new TextEncoder().encode(text)), 200)
            },
          }),
        ),
    })
    open('/')
    expect(await screen.findByText('Novo incidente em CELL-9: Congestionamento')).toBeInTheDocument()
    expect(screen.getByText('Ao vivo')).toBeInTheDocument()
    await waitFor(() => expect(calls.filter((call) => call.path === '/overview').length).toBeGreaterThan(1))
  })

  it('sem a conexão de eventos, a tela se atualiza por consulta', async () => {
    let active = 2
    fakeApi({ ...base, 'GET /overview': () => ({ ...OVERVIEW, active_incidents: active }) })
    open('/')
    expect(await screen.findByRole('group', { name: 'Incidentes ativos' })).toHaveTextContent('Incidentes ativos2')
    expect(screen.getByText('Reconectando')).toBeInTheDocument()
    active = 7
    await waitFor(() =>
      expect(screen.getByRole('group', { name: 'Incidentes ativos' })).toHaveTextContent('Incidentes ativos7'),
    )
  })

  it('o operador reconhece um incidente com nota', async () => {
    let current = incident()
    const calls = fakeApi({
      ...base,
      'GET /incidents/inc': () => current,
      'PATCH /incidents/inc/status': () => (current = incident({ status: 'ACKNOWLEDGED' })),
    })
    open('/incidentes/inc')
    await userEvent.click(await screen.findByRole('button', { name: 'Reconhecer' }))
    const dialog = await screen.findByRole('dialog', { name: 'Reconhecer incidente' })
    await userEvent.type(within(dialog).getByLabelText(/Nota/), 'Equipe avisada')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Confirmar' }))
    expect(await screen.findByText('Reconhecido')).toBeInTheDocument()
    const patch = calls.find((call) => call.method === 'PATCH')
    expect(JSON.parse(patch?.body ?? '')).toEqual({ status: 'ACKNOWLEDGED', note: 'Equipe avisada' })
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Reconhecer' })).not.toBeInTheDocument())
  })

  it('se outro operador agiu antes, mostra o conflito e o estado atual', async () => {
    let current = incident()
    fakeApi({
      ...base,
      'GET /incidents/inc': () => current,
      'PATCH /incidents/inc/status': () => {
        current = incident({ status: 'RESOLVED' })
        return new Failure(409, 'invalid_transition', 'O incidente já foi resolvido')
      },
    })
    open('/incidentes/inc')
    await userEvent.click(await screen.findByRole('button', { name: 'Resolver' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Confirmar' }))
    expect(await screen.findByText('O incidente já foi resolvido')).toBeInTheDocument()
    expect(await screen.findByText('Resolvido')).toBeInTheDocument()
  })

  it('quem só lê não vê ações de incidente nem de simulação', async () => {
    fakeApi({ ...base, 'GET /auth/me': READER, 'GET /regions': [] })
    open('/incidentes/inc')
    expect(await screen.findByText(/Aberto por degradação de backhaul/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Reconhecer' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Monitoramento' }))
    expect(await screen.findByText('Iniciar e injetar exige o papel de operador.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Iniciar simulação' })).not.toBeInTheDocument()
  })

  it('o operador injeta uma degradação na simulação em andamento', async () => {
    const calls = fakeApi({
      ...base,
      'GET /regions': [],
      'GET /simulation-sessions': [session()],
      'POST /simulation-sessions/sessao/injections': session(),
    })
    open('/monitoramento')
    await userEvent.click(await screen.findByRole('button', { name: 'Injetar degradação' }))
    await waitFor(() => expect(calls.some((call) => call.path.endsWith('/injections'))).toBe(true))
    expect(JSON.parse(calls.find((call) => call.path.endsWith('/injections'))?.body ?? '')).toEqual({
      cell_code: 'CELL-1',
      event_type: 'backhaul_degradation',
      severity: 0.9,
      duration_minutes: 120,
    })
  })

  it('as regiões criadas pela simulação aparecem sem recarregar a página', async () => {
    let started = false
    fakeApi({
      ...base,
      'GET /regions': () => (started ? [{ id: 'r1', name: 'Centro', state: 'SP' }] : []),
      'GET /cells': [],
      'GET /simulation-sessions': () => (started ? [session()] : []),
      'POST /simulation-sessions': () => {
        started = true
        return session({ status: 'REQUESTED', simulation_run_id: null })
      },
    })
    open('/monitoramento')
    expect(await screen.findByText('Nenhuma região cadastrada')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Iniciar simulação' }))
    expect(await screen.findByRole('combobox', { name: 'Região' })).toHaveTextContent('Centro/SP')
  })

  it('endereço desconhecido oferece o caminho de volta', async () => {
    fakeApi(base)
    open('/nada')
    expect(await screen.findByText('Página não encontrada')).toBeInTheDocument()
  })
})
