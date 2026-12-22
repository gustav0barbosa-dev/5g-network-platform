import { vi } from 'vitest'
import type { Analysis, IncidentDetail, Overview, Session, User } from '@/api/types'

export interface Call {
  method: string
  path: string
  query: URLSearchParams
  body: string
  headers: Headers
}
type Reply = unknown | ((call: Call) => unknown)

export class Failure {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly message: string,
  ) {}
}

/** API falsa: responde por "MÉTODO /caminho" e guarda o que foi pedido. /events nunca conecta, salvo indicação. */
export function fakeApi(replies: Record<string, Reply>): Call[] {
  const calls: Call[] = []
  vi.stubGlobal('fetch', async (input: Request | string, init?: RequestInit) => {
    const request = input instanceof Request ? input : toRequest(input, init)
    const url = new URL(request.url)
    const call: Call = {
      method: request.method,
      path: url.pathname.replace('/api/v1', ''),
      query: url.searchParams,
      body: await request.text(),
      headers: request.headers,
    }
    calls.push(call)
    const reply = replies[`${call.method} ${call.path}`]
    const value = typeof reply === 'function' ? await reply(call) : reply
    if (value instanceof Response) return value
    if (value === undefined) return json(404, { error: { code: 'not_found', message: 'Não encontrado', details: [] } })
    if (value instanceof Failure) {
      return json(value.status, { error: { code: value.code, message: value.message, details: [] } })
    }
    return json(200, value)
  })
  return calls
}

// O AbortSignal do jsdom não é o que o Request do Node espera, e aqui ele não faz falta.
function toRequest(path: string, init: RequestInit = {}): Request {
  return new Request(new URL(path, window.location.origin), { ...init, signal: undefined })
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

export const OPERATOR: User = { username: 'ana', role: 'operator' }
export const READER: User = { username: 'rui', role: 'reader' }

export const analysis = (id: string, startedAt: string): Analysis =>
  ({
    id,
    simulation_run_id: `sim-${id}`,
    mode: 'batch',
    started_at: startedAt,
    ended_at: startedAt,
    created_at: startedAt,
    anomalies: 1,
    incidents: 1,
  }) as unknown as Analysis

export const session = (changes: Partial<Session> = {}): Session => ({
  id: 'sessao',
  name: 'Demo',
  speed: 60,
  hours: 24,
  status: 'RUNNING',
  responding: true,
  requested_by: 'ana',
  simulation_run_id: 'sim-viva',
  analysis_run_id: null,
  cell_codes: ['CELL-1', 'CELL-2'],
  data_time: '2026-02-09T14:00:00Z',
  sent: 1200,
  message: null,
  created_at: '2026-12-21T12:00:00Z',
  updated_at: '2026-12-21T12:00:00Z',
  ...changes,
})

const zeros = { CRITICAL: 0, HIGH: 0, MEDIUM: 0, LOW: 0 }
export const OVERVIEW = {
  cells: { total: 3, online: 3, offline: 0, attention: 0, critical: 0 },
  active_incidents: 2,
  active_by_severity: { ...zeros, HIGH: 2 },
  incidents_by_status: { OPEN: 2, ACKNOWLEDGED: 0, RESOLVED: 0, DISMISSED: 0 },
  average_risk: 61.5,
  regions: [],
} as unknown as Overview

export const incident = (changes: Partial<IncidentDetail> = {}): IncidentDetail =>
  ({
    id: 'inc',
    analysis_run_id: 'a1',
    cell_id: 'c1',
    cell_code: 'CELL-1',
    classification: 'backhaul_degradation',
    severity: 'HIGH',
    risk_score: 61.5,
    status: 'OPEN',
    opened_at: '2026-02-09T14:00:00Z',
    anomalies: [],
    events: [
      {
        sequence: 1,
        event_type: 'opened',
        actor: 'system',
        occurred_at: '2026-02-09T14:00:00Z',
        details: { classification: 'backhaul_degradation', score: 61.5, severity: 'HIGH' },
        from_status: null,
        to_status: 'OPEN',
        note: null,
      },
    ],
    ...changes,
  }) as unknown as IncidentDetail
