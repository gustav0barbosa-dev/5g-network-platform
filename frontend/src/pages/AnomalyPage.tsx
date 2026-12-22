import { Link as RouterLink, useParams } from 'react-router-dom'
import { Box, Button, Link, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material'
import { useAnomaly, useSeries } from '@/api/queries'
import type { AnomalyDetail, Assessment, Explanation } from '@/api/types'
import { CompositionBar, CompositionLegend } from '@/charts/Composition'
import { ChartLegend, MetricChart } from '@/charts/MetricChart'
import {
  CLASSIFICATION,
  INDICATORS,
  SEVERITY,
  STAGE,
  formatDateTime,
  formatDuration,
  formatNumber,
  variableLabel,
  withUnit,
  type Indicator,
} from '@/format'
import { QueryState } from '@/ui/QueryState'
import { PageHeader, Section, SeverityLabel } from '@/ui/common'

const HOUR = 3_600_000

export default function AnomalyPage() {
  const { id = '' } = useParams()
  return <QueryState query={useAnomaly(id)}>{(anomaly) => <Detail anomaly={anomaly} />}</QueryState>
}

function Detail({ anomaly }: { anomaly: AnomalyDetail }) {
  return (
    <>
      <PageHeader
        title={`${CLASSIFICATION[anomaly.classification]} em ${anomaly.cell_code}`}
        subtitle={
          <>
            <SeverityLabel severity={anomaly.severity} /> · {formatDateTime(anomaly.started_at)} a{' '}
            {formatDateTime(anomaly.ended_at)} ({formatDuration(anomaly.started_at, anomaly.ended_at)})
          </>
        }
        actions={
          anomaly.incident_id && (
            <Button component={RouterLink} to={`/incidentes/${anomaly.incident_id}`} variant="contained">
              Abrir incidente
            </Button>
          )
        }
      />
      <Stack spacing={2.5}>
        <Context anomaly={anomaly} />
        <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: 'repeat(auto-fit, minmax(min(420px, 100%), 1fr))' }}>
          {anomaly.assessments.map((item) => (
            <Stage
              key={item.stage}
              assessment={item}
              explanations={anomaly.explanations.filter((explanation) => explanation.stage === item.stage)}
            />
          ))}
        </Box>
      </Stack>
    </>
  )
}

/** Os indicadores que mais se desviaram, com o que veio antes e depois da anomalia. */
function Context({ anomaly }: { anomaly: AnomalyDetail }) {
  const hours = Math.min(120, Math.ceil((Date.parse(anomaly.ended_at) - Date.parse(anomaly.started_at)) / HOUR) + 3)
  const series = useSeries({
    cellId: anomaly.cell_id,
    analysisId: anomaly.analysis_run_id,
    simulationId: null,
    hours,
    bucket: '5m',
    end: new Date(Date.parse(anomaly.ended_at) + HOUR).toISOString(),
  })
  const deviated = anomaly.explanations
    .findLast((item) => item.method === 'seasonal_deviation')
    ?.factors.map((factor) => factor.indicator as Indicator)
  const indicators: Indicator[] = deviated?.length ? deviated : ['availability']
  return (
    <Section title="Indicadores em volta da anomalia">
      <QueryState query={series}>
        {(data) => (
          <Stack spacing={1.5}>
            <ChartLegend hasBand={data.points.some((point) => Object.keys(point.expected).length > 0)} />
            <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(min(300px, 100%), 1fr))' }}>
              {indicators.map((indicator) => (
                <MetricChart key={indicator} indicator={indicator} series={data} anomalies={[anomaly]} />
              ))}
            </Box>
          </Stack>
        )}
      </QueryState>
    </Section>
  )
}

function Stage({ assessment, explanations }: { assessment: Assessment; explanations: Explanation[] }) {
  const deviation = explanations.find((item) => item.method === 'seasonal_deviation')
  const reason = explanations.find((item) => item.method !== 'seasonal_deviation') ?? deviation
  return (
    <Section
      title={STAGE[assessment.stage]}
      aside={<Typography variant="body2">{formatDateTime(assessment.assessed_at)}</Typography>}
    >
      <Stack spacing={2}>
        <div>
          <Typography component="p" sx={{ fontSize: 30, fontWeight: 600, lineHeight: 1.2 }}>
            {formatNumber(assessment.score)}
            <Typography component="span" color="text.secondary">
              {' '}
              de 100 · {SEVERITY[assessment.severity]}
            </Typography>
          </Typography>
          <Typography color="text.secondary">
            {CLASSIFICATION[assessment.classification]}
            {assessment.confidence !== null
              ? `, confiança de ${formatNumber(assessment.confidence * 100, 0)}%`
              : ', definida por regra'}
          </Typography>
        </div>
        <div>
          <Typography component="h3" variant="body2" fontWeight={600} sx={{ mb: 0.75 }}>
            O que compõe o risco, em pontos
          </Typography>
          <CompositionBar points={assessment.points} label="Composição do risco" />
          <Box sx={{ mt: 1 }}>
            <CompositionLegend points={assessment.points} />
          </Box>
        </div>
        {reason && (
          <div>
            <Typography component="h3" variant="body2" fontWeight={600}>
              Por que este alerta
            </Typography>
            <Typography data-testid="explanation">{reason.summary}</Typography>
          </div>
        )}
        {deviation && deviation.factors.length > 0 && <Deviations explanation={deviation} />}
        {reason && reason.factors.some((factor) => 'variable' in factor) && <Reasons explanation={reason} />}
      </Stack>
    </Section>
  )
}

function Deviations({ explanation }: { explanation: Explanation }) {
  return (
    <Table size="small" aria-label="Desvios em relação ao esperado">
      <TableHead>
        <TableRow>
          <TableCell>Indicador</TableCell>
          <TableCell align="right">Observado</TableCell>
          <TableCell align="right">Esperado</TableCell>
          <TableCell align="right">Desvio</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {explanation.factors.map((factor) => {
          const { label, unit } = INDICATORS[factor.indicator as Indicator]
          return (
            <TableRow key={label}>
              <TableCell>{label}</TableCell>
              <TableCell align="right">{withUnit(factor.observed as number, unit, 2)}</TableCell>
              <TableCell align="right">{withUnit(factor.expected as number, unit, 2)}</TableCell>
              <TableCell align="right">{formatNumber(factor.deviation as number)}</TableCell>
            </TableRow>
          )
        })}
      </TableBody>
    </Table>
  )
}

function Reasons({ explanation }: { explanation: Explanation }) {
  return (
    <div>
      <Typography component="h3" variant="body2" fontWeight={600}>
        {explanation.method === 'shap'
          ? 'O que mais pesou na classificação do modelo (SHAP)'
          : 'Condições da regra de classificação'}
      </Typography>
      <Stack component="ul" sx={{ m: 0, pl: 2.5 }}>
        {explanation.factors.map((factor) => (
          <Typography component="li" variant="body2" key={String(factor.variable)}>
            {variableLabel(String(factor.variable))}: {formatNumber(factor.value as number | null, 2)}
            {typeof factor.shap === 'number' && ` (peso ${formatNumber(factor.shap, 2)})`}
          </Typography>
        ))}
      </Stack>
      <Link component={RouterLink} to="/risco" variant="body2">
        Ver como o risco se distribui nesta análise
      </Link>
    </div>
  )
}
