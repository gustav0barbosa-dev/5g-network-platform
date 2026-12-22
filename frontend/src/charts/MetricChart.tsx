import { useMemo } from 'react'
import { Box, Paper, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography, useTheme } from '@mui/material'
import { Area, ComposedChart, Line, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis, CartesianGrid } from 'recharts'
import type { Anomaly, MetricSeries } from '@/api/types'
import { INDICATORS, formatDate, formatDateTime, formatNumber, formatTime, withUnit, type Indicator } from '@/format'
import { SEVERITY_COLOR, chartColors } from '@/theme'
import { chartRows, type ChartRow } from './rows'

interface Props {
  series: MetricSeries
  indicator: Indicator
  anomalies: Anomaly[]
  asTable?: boolean
  height?: number
}

export function MetricChart({ series, indicator, anomalies, asTable = false, height = 170 }: Props) {
  const colors = chartColors(useTheme())
  const { label, unit } = INDICATORS[indicator]
  const rows = useMemo(() => chartRows(series, indicator), [series, indicator])
  const known = rows.filter((row) => row.value !== null)
  const last = known.at(-1)
  const domain: [number, number] = [Date.parse(series.start), Date.parse(series.end)]
  const spansDays = domain[1] - domain[0] > 36 * 3_600_000
  const title = `${label}${unit ? ` (${unit})` : ''}`

  return (
    <Paper component="figure" variant="outlined" sx={{ m: 0, p: 2, minWidth: 0 }} aria-label={title} data-testid={`chart-${indicator}`}>
      <Box component="figcaption" sx={{ display: 'flex', justifyContent: 'space-between', mb: 1, gap: 1 }}>
        <Typography component="h3" variant="body2" fontWeight={600}>
          {title}
        </Typography>
        <Typography variant="body2" sx={{ fontVariantNumeric: 'tabular-nums' }}>
          {last ? withUnit(last.value, unit, 2) : 'sem medições'}
        </Typography>
      </Box>
      {asTable ? (
        <SeriesTable rows={known} unit={unit} label={title} />
      ) : (
        <Box sx={{ height }} role="img" aria-label={`Gráfico de ${title}, com ${known.length} pontos. Use "Ver tabelas" para os valores`}>
          <ResponsiveContainer>
            <ComposedChart data={rows} margin={{ top: 4, right: 4, bottom: 0, left: 0 }} syncId="metricas" accessibilityLayer={false}>
              <CartesianGrid vertical={false} stroke={colors.grid} />
              <XAxis
                dataKey="time"
                type="number"
                scale="time"
                domain={domain}
                tickFormatter={spansDays ? formatDate : formatTime}
                tick={{ fontSize: 11, fill: colors.text }}
                stroke={colors.axis}
                tickLine={false}
                minTickGap={36}
              />
              <YAxis
                width={44}
                domain={indicator === 'availability' ? [(min: number) => Math.min(Math.floor(min), 95), 100] : ['auto', 'auto']}
                tickFormatter={(value: number) => formatNumber(value)}
                tick={{ fontSize: 11, fill: colors.text }}
                axisLine={false}
                tickLine={false}
              />
              {anomalies.map((item) => (
                <ReferenceArea
                  key={item.id}
                  x1={Math.max(Date.parse(item.started_at), domain[0])}
                  x2={Math.min(Date.parse(item.ended_at), domain[1])}
                  fill={SEVERITY_COLOR[item.severity]}
                  fillOpacity={0.22}
                  ifOverflow="hidden"
                />
              ))}
              <Area dataKey="band" stroke="none" fill={colors.band} fillOpacity={0.2} isAnimationActive={false} activeDot={false} />
              <Line
                dataKey="value"
                stroke={colors.series[0]}
                strokeWidth={2}
                strokeLinecap="round"
                dot={false}
                activeDot={{ r: 4, stroke: colors.surface, strokeWidth: 2 }}
                isAnimationActive={false}
              />
              <Tooltip
                cursor={{ stroke: colors.axis }}
                isAnimationActive={false}
                content={({ active, payload }) => {
                  const row = payload?.[0]?.payload as ChartRow | undefined
                  if (!active || !row || row.value === null) return null
                  return (
                    <Paper elevation={3} sx={{ px: 1.25, py: 0.75 }}>
                      <Typography fontWeight={600}>{withUnit(row.value, unit, 2)}</Typography>
                      {row.band && (
                        <Typography variant="caption" component="div">
                          Esperado: {formatNumber(row.band[0], 2)} a {formatNumber(row.band[1], 2)}
                        </Typography>
                      )}
                      <Typography variant="caption" color="text.secondary">
                        {formatDateTime(row.time)}
                      </Typography>
                    </Paper>
                  )
                }}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </Box>
      )}
    </Paper>
  )
}

function SeriesTable({ rows, unit, label }: { rows: ChartRow[]; unit: string; label: string }) {
  return (
    <TableContainer sx={{ maxHeight: 240 }} tabIndex={0} role="region" aria-label={`Valores de ${label}`}>
      <Table size="small" stickyHeader>
        <TableHead>
          <TableRow>
            <TableCell>Horário</TableCell>
            <TableCell align="right">Valor</TableCell>
            <TableCell align="right">Esperado</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {[...rows].reverse().map((row) => (
            <TableRow key={row.time}>
              <TableCell>{formatDateTime(row.time)}</TableCell>
              <TableCell align="right">{withUnit(row.value, unit, 2)}</TableCell>
              <TableCell align="right">
                {row.band ? `${formatNumber(row.band[0], 2)} a ${formatNumber(row.band[1], 2)}` : '—'}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  )
}

export function ChartLegend({ hasBand }: { hasBand: boolean }) {
  const colors = chartColors(useTheme())
  const items = [
    { label: 'Medido', color: colors.series[0], height: 2, opacity: 1 },
    ...(hasBand ? [{ label: 'Faixa esperada para o horário', color: colors.band, height: 12, opacity: 0.35 }] : []),
    { label: 'Anomalia, na cor da severidade', color: SEVERITY_COLOR.HIGH, height: 12, opacity: 0.4 },
  ]
  return (
    <Box component="ul" aria-label="Legenda" sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, listStyle: 'none', p: 0, m: 0 }}>
      {items.map((item) => (
        <Typography key={item.label} component="li" variant="body2" color="text.secondary" sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
          <Box component="span" aria-hidden sx={{ width: 18, height: item.height, bgcolor: item.color, opacity: item.opacity, borderRadius: 0.5 }} />
          {item.label}
        </Typography>
      ))}
    </Box>
  )
}
