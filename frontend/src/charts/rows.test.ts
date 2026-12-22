import { describe, expect, it } from 'vitest'
import type { MetricSeries, SeriesPoint } from '@/api/types'
import { chartRows } from './rows'

const point = (timestamp: string, latency: number | null, expected = {}) =>
  ({ timestamp, latency_ms: latency, expected }) as unknown as SeriesPoint
const series = (points: SeriesPoint[]) => ({ bucket: '5m', points }) as unknown as MetricSeries

describe('chartRows', () => {
  it('leva o valor e a faixa esperada', () => {
    const expected = { latency_ms: { low: 10, median: 12, high: 14 } }
    expect(chartRows(series([point('2026-02-09T12:00:00Z', 20, expected)]), 'latency_ms')).toEqual([
      { time: Date.parse('2026-02-09T12:00:00Z'), value: 20, band: [10, 14] },
    ])
  })

  it('interrompe a linha onde faltam medições', () => {
    const rows = chartRows(
      series([point('2026-02-09T12:00:00Z', 20), point('2026-02-09T12:05:00Z', 21), point('2026-02-09T13:00:00Z', 22)]),
      'latency_ms',
    )
    expect(rows.map((row) => row.value)).toEqual([20, 21, null, 22])
  })
})
