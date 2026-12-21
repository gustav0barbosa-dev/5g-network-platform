import type { Bucket, MetricSeries } from '@/api/types'
import type { Indicator } from '@/format'

const WIDTH_MS: Record<Bucket, number> = { '5m': 300_000, '1h': 3_600_000, '1d': 86_400_000 }

export interface ChartRow {
  time: number
  value: number | null
  band: [number, number] | null
}

/** Pontos do gráfico. Um intervalo sem medição vira uma linha vazia: a linha se interrompe em vez de atravessar. */
export function chartRows(series: MetricSeries, indicator: Indicator): ChartRow[] {
  const width = WIDTH_MS[series.bucket]
  const rows: ChartRow[] = []
  for (const point of series.points) {
    const time = Date.parse(point.timestamp)
    const previous = rows.at(-1)
    if (previous && time - previous.time > width) rows.push({ time: previous.time + width, value: null, band: null })
    const expected = point.expected[indicator]
    rows.push({ time, value: point[indicator], band: expected ? [expected.low, expected.high] : null })
  }
  return rows
}
