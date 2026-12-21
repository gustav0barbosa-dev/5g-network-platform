import { describe, expect, it } from 'vitest'
import { formatDateTime, formatDuration, formatNumber, variableLabel, withUnit } from './format'
import { incident } from './test/server'
import { describeEvent } from './pages/incidentEvents'
import type { IncidentEvent } from './api/types'

describe('format', () => {
  it('mostra o horário de São Paulo, qualquer que seja o do navegador', () => {
    expect(formatDateTime('2026-02-10T01:30:00Z')).toBe('09/02/2026 22:30')
  })

  it('formata duração e números', () => {
    expect(formatDuration('2026-02-10T01:00:00Z', '2026-02-10T01:45:00Z')).toBe('45 min')
    expect(formatDuration('2026-02-10T01:00:00Z', '2026-02-10T03:05:00Z')).toBe('2 h 5 min')
    expect(formatNumber(null)).toBe('—')
    expect(withUnit(1234.56, 'ms')).toBe('1.234,6 ms')
    expect(withUnit(null, '%')).toBe('—')
  })

  it('traduz as variáveis das explicações', () => {
    expect(variableLabel('deviation_latency_ms')).toBe('Desvio de latência')
    expect(variableLabel('deviation_sinr')).toBe('Desvio de SINR')
    expect(variableLabel('desconhecida')).toBe('desconhecida')
  })
})

describe('describeEvent', () => {
  const event = (changes: Partial<IncidentEvent>) => describeEvent({ ...incident().events[0], ...changes })

  it('descreve cada tipo de evento', () => {
    expect(event({})).toBe('Aberto por degradação de backhaul, risco 61,5 (alta)')
    expect(event({ event_type: 'reclassified', details: { from: 'congestion', to: 'interference' } })).toBe(
      'Reclassificado de congestionamento para interferência',
    )
    expect(
      event({
        event_type: 'risk_increased',
        details: { from_score: 40, to_score: 60, from_severity: 'MEDIUM', to_severity: 'HIGH' },
      }),
    ).toBe('Risco subiu de 40 (média) para 60 (alta)')
    expect(event({ event_type: 'status_changed', details: {}, from_status: 'OPEN', to_status: 'RESOLVED' })).toBe(
      'Aberto → Resolvido',
    )
  })
})
