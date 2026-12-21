import { Link as RouterLink } from 'react-router-dom'
import {
  Box,
  Link,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
  useTheme,
} from '@mui/material'
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { useRiskSummary } from '@/api/queries'
import type { RiskSummary, Severity } from '@/api/types'
import { CompositionBar, CompositionLegend } from '@/charts/Composition'
import { CLASSIFICATION, COMPONENTS, COMPONENT_NAMES, SEVERITIES, SEVERITY, formatDateTime, formatNumber } from '@/format'
import { chartColors } from '@/theme'
import { Empty, QueryState } from '@/ui/QueryState'
import { PageHeader, RiskMeter, Section, SeverityDot, SeverityLabel, StatTile } from '@/ui/common'

const TWO_COLUMNS = { xs: 'minmax(0, 1fr)', lg: 'repeat(2, minmax(0, 1fr))' }

export default function RiskPage() {
  const { analysisId } = useAnalysis()
  const query = useRiskSummary(analysisId)
  const none = <Empty title="Sem anomalias para avaliar">O risco aparece quando a análise tiver um alerta.</Empty>
  return (
    <>
      <PageHeader title="Risco" subtitle="Distribuição, composição e maiores riscos das anomalias" />
      {analysisId === null ? (
        none
      ) : (
        <QueryState query={query} empty={{ when: (data) => data.anomalies === 0, show: none }}>
          {(data) => (
            <Stack spacing={2.5}>
              <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))' }}>
                <StatTile
                  label="Score médio"
                  value={formatNumber(data.average_score)}
                  hint={data.anomalies === 1 ? '1 anomalia' : `${data.anomalies} anomalias`}
                />
                {SEVERITIES.map((severity) => (
                  <StatTile
                    key={severity}
                    label={`Severidade ${SEVERITY[severity].toLowerCase()}`}
                    value={data.by_severity[severity]}
                    hint={<RiskShare severity={severity} data={data} />}
                  />
                ))}
              </Box>
              <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: TWO_COLUMNS }}>
                <Histogram data={data} />
                <Composition data={data} />
              </Box>
              <Top data={data} />
            </Stack>
          )}
        </QueryState>
      )}
    </>
  )
}

function RiskShare({ severity, data }: { severity: Severity; data: RiskSummary }) {
  return (
    <>
      <SeverityDot severity={severity} /> {formatNumber((100 * data.by_severity[severity]) / data.anomalies, 0)}% das anomalias
    </>
  )
}

function Histogram({ data }: { data: RiskSummary }) {
  const colors = chartColors(useTheme())
  const rows = data.histogram.map((bin) => ({ ...bin, middle: (bin.lower + bin.upper) / 2 }))
  const text = data.histogram.map((bin) => `${bin.lower} a ${bin.upper}: ${bin.anomalies}`).join('; ')
  const tick = { fontSize: 12, fill: colors.text }
  return (
    <Section title="Anomalias por faixa de score">
      <Box sx={{ height: 260 }} role="img" aria-label={`Anomalias por faixa de score. ${text}`}>
        <ResponsiveContainer>
          <BarChart data={rows} margin={{ top: 20, right: 8, bottom: 0, left: 0 }} accessibilityLayer={false}>
            <CartesianGrid vertical={false} stroke={colors.grid} />
            <XAxis
              dataKey="middle"
              type="number"
              domain={[0, 100]}
              ticks={[0, 25, 50, 75, 100]}
              tick={tick}
              stroke={colors.axis}
              tickLine={false}
            />
            <YAxis allowDecimals={false} width={40} tick={tick} axisLine={false} tickLine={false} />
            <Tooltip
              isAnimationActive={false}
              cursor={{ fill: colors.grid, opacity: 0.5 }}
              formatter={(value) => [value, 'Anomalias']}
              labelFormatter={(middle: number) => `Score de ${middle - 5} a ${middle + 5}`}
              contentStyle={{ background: colors.surface, borderColor: colors.axis, borderRadius: 8 }}
            />
            <Bar dataKey="anomalies" fill={colors.series[0]} barSize={24} radius={[4, 4, 0, 0]} isAnimationActive={false} />
            {/* Só a marca no gráfico: quem decide se há incidente é a API (incidents/rules.py). */}
            <ReferenceLine
              x={25}
              stroke={colors.text}
              strokeDasharray="6 4"
              label={{ value: 'Mínimo para incidente: 25', position: 'insideTopLeft', fontSize: 12, fill: colors.text, dy: -18 }}
            />
          </BarChart>
        </ResponsiveContainer>
      </Box>
    </Section>
  )
}

function Composition({ data }: { data: RiskSummary }) {
  const weights = COMPONENT_NAMES.map(
    (name) => `${COMPONENTS[name].toLowerCase()} ${formatNumber(data.weights[name] * 100, 0)}%`,
  )
  return (
    <Section title="Composição média do score">
      <Stack spacing={2}>
        {data.composition.map((item) => (
          <div key={item.severity}>
            <Stack direction="row" justifyContent="space-between" sx={{ mb: 0.5 }}>
              <SeverityLabel severity={item.severity} />
              <Typography variant="body2" color="text.secondary">
                {item.anomalies} {item.anomalies === 1 ? 'anomalia' : 'anomalias'}
              </Typography>
            </Stack>
            <CompositionBar points={item.points} label="Pontos médios" />
          </div>
        ))}
        <CompositionLegend />
        <Typography variant="body2" color="text.secondary">
          Pesos da política {data.risk_policy_version}: {weights.join(', ')}. Em quedas de célula o score tem um mínimo, e a
          soma dos componentes pode ficar abaixo dele.
        </Typography>
      </Stack>
    </Section>
  )
}

function Top({ data }: { data: RiskSummary }) {
  return (
    <Section title="Maiores riscos">
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Célula</TableCell>
              <TableCell>Tipo</TableCell>
              <TableCell>Início</TableCell>
              <TableCell>Risco</TableCell>
              <TableCell sx={{ width: '30%' }}>Composição</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {data.top.map((item) => (
              <TableRow key={item.id}>
                <TableCell>
                  <Link component={RouterLink} to={`/anomalias/${item.id}`}>
                    {item.cell_code}
                  </Link>
                </TableCell>
                <TableCell>{CLASSIFICATION[item.classification]}</TableCell>
                <TableCell>{formatDateTime(item.started_at)}</TableCell>
                <TableCell>
                  <RiskMeter score={item.score} severity={item.severity} />
                </TableCell>
                <TableCell>
                  <CompositionBar points={item.points} label="Composição" />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Section>
  )
}
