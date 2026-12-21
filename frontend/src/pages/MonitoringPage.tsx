import { useState } from 'react'
import { Link as RouterLink, useSearchParams } from 'react-router-dom'
import { Autocomplete, Box, Button, Link, MenuItem, Stack, TextField, Typography } from '@mui/material'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { useAnomalies, useCells, useRegions, useSeries } from '@/api/queries'
import type { Bucket, Cell, MetricSeries, Region } from '@/api/types'
import { ChartLegend, MetricChart } from '@/charts/MetricChart'
import { CLASSIFICATION, INDICATOR_NAMES, formatDateTime } from '@/format'
import { SimulationPanel } from '@/pages/SimulationPanel'
import { Empty, QueryState } from '@/ui/QueryState'
import { PageHeader, Section, SeverityLabel } from '@/ui/common'

const WINDOWS: { hours: number; label: string; bucket: Bucket }[] = [
  { hours: 6, label: '6 horas', bucket: '5m' },
  { hours: 24, label: '24 horas', bucket: '5m' },
  { hours: 24 * 7, label: '7 dias, por hora', bucket: '1h' },
  { hours: 24 * 31, label: '31 dias, por dia', bucket: '1d' },
]

export default function MonitoringPage() {
  const regions = useRegions()
  return (
    <>
      <PageHeader title="Monitoramento" subtitle="Indicadores por célula, com a faixa esperada para o horário" />
      <Stack spacing={2.5}>
        <QueryState query={regions}>{(items) => <Network regions={items} />}</QueryState>
      </Stack>
    </>
  )
}

function Network({ regions }: { regions: Region[] }) {
  const { liveSession } = useAnalysis()
  const [params, setParams] = useSearchParams()
  // A escolha fica no endereço: dá para voltar, recarregar e enviar o link.
  const update = (changes: Record<string, string | null>) =>
    setParams(
      (previous) => {
        for (const [name, value] of Object.entries(changes)) {
          if (value === null) previous.delete(name)
          else previous.set(name, value)
        }
        return previous
      },
      { replace: true },
    )
  const region = regions.find((item) => item.id === params.get('regiao')) ?? regions[0] ?? null
  const cells = useCells(region?.id ?? null)
  // Uma região pode ter células de outras simulações; na ao vivo, só interessam as dela.
  const live = new Set(liveSession?.cell_codes)
  const inUse = (cells.data ?? []).filter((item) => live.size === 0 || live.has(item.cell_code))
  const options = inUse.length > 0 ? inUse : (cells.data ?? [])
  const cell = options.find((item) => item.id === params.get('celula')) ?? options[0] ?? null

  return (
    <>
      <SimulationPanel cellCode={cell?.cell_code ?? null} />
      {region === null ? (
        <Empty title="Nenhuma região cadastrada">Inicie uma simulação para criar a rede.</Empty>
      ) : (
        <>
          <Stack direction="row" flexWrap="wrap" gap={2} role="group" aria-label="Filtros">
            <TextField
              select
              label="Região"
              value={region.id}
              onChange={(event) => update({ regiao: event.target.value, celula: null })}
              sx={{ minWidth: 200 }}
            >
              {regions.map((item) => (
                <MenuItem key={item.id} value={item.id}>
                  {item.name}/{item.state}
                </MenuItem>
              ))}
            </TextField>
            {cell && (
              <Autocomplete
                options={options}
                value={cell}
                disableClearable
                getOptionLabel={(item: Cell) => item.cell_code}
                isOptionEqualToValue={(a, b) => a.id === b.id}
                onChange={(_, item) => update({ regiao: region.id, celula: item.id })}
                renderInput={(props) => <TextField {...props} label="Célula" />}
                sx={{ width: 200 }}
              />
            )}
            <PeriodSelect params={params} update={update} />
          </Stack>
          <QueryState
            query={cells}
            empty={{ when: (items) => items.length === 0, show: <Empty title="Região sem células" /> }}
          >
            {() => cell && <CellMetrics cell={cell} params={params} update={update} />}
          </QueryState>
        </>
      )}
    </>
  )
}

interface PeriodProps {
  params: URLSearchParams
  update: (changes: Record<string, string | null>) => void
}

function windowOf(params: URLSearchParams) {
  return WINDOWS.find((item) => String(item.hours) === params.get('horas')) ?? WINDOWS[0]
}

function PeriodSelect({ params, update }: PeriodProps) {
  return (
    <TextField
      select
      label="Período"
      value={windowOf(params).hours}
      onChange={(event) => update({ horas: event.target.value })}
      sx={{ minWidth: 180 }}
    >
      {WINDOWS.map((item) => (
        <MenuItem key={item.hours} value={item.hours}>
          {item.label}
        </MenuItem>
      ))}
    </TextField>
  )
}

function CellMetrics({ cell, params, update }: PeriodProps & { cell: Cell }) {
  const { analysisId, simulationId, liveSession } = useAnalysis()
  const [asTable, setAsTable] = useState(false)
  const { hours, bucket } = windowOf(params)
  const end = params.get('ate')
  const query = useSeries({
    cellId: cell.id,
    analysisId,
    simulationId,
    hours,
    bucket,
    end,
    refresh: liveSession !== null && end === null,
  })
  const move = (series: MetricSeries, direction: number) =>
    update({ ate: new Date(Date.parse(series.end) + direction * hours * 3_600_000).toISOString() })

  return (
    <QueryState query={query}>
      {(series) => (
        <>
          <Stack direction="row" flexWrap="wrap" alignItems="center" justifyContent="space-between" gap={1.5}>
            <Typography>
              <strong>{cell.cell_code}</strong> · {formatDateTime(series.start)} a {formatDateTime(series.end)}
            </Typography>
            <Stack direction="row" gap={1}>
              <Button size="small" onClick={() => move(series, -1)}>
                Período anterior
              </Button>
              <Button size="small" disabled={end === null} onClick={() => move(series, 1)}>
                Próximo período
              </Button>
              <Button size="small" disabled={end === null} onClick={() => update({ ate: null })}>
                Mais recente
              </Button>
              <Button size="small" aria-pressed={asTable} onClick={() => setAsTable(!asTable)}>
                {asTable ? 'Ver gráficos' : 'Ver tabelas'}
              </Button>
            </Stack>
          </Stack>
          {series.points.length === 0 ? (
            <Empty title="Sem medições neste período">
              Escolha outro período, ou outra análise no topo da página.
            </Empty>
          ) : (
            <Charts cell={cell} series={series} asTable={asTable} />
          )}
        </>
      )}
    </QueryState>
  )
}

function Charts({ cell, series, asTable }: { cell: Cell; series: MetricSeries; asTable: boolean }) {
  const { analysisId } = useAnalysis()
  const anomalies = useAnomalies({ analysisId, cellId: cell.id, start: series.start, end: series.end, limit: 200 })
  // Sem análise ainda, a consulta não roda: não há anomalias.
  const found = analysisId === null ? [] : (anomalies.data ?? [])
  return (
    <>
      <ChartLegend hasBand={series.points.some((point) => Object.keys(point.expected).length > 0)} />
      <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fill, minmax(min(340px, 100%), 1fr))' }}>
        {INDICATOR_NAMES.map((indicator) => (
          <MetricChart key={indicator} indicator={indicator} series={series} anomalies={found} asTable={asTable} />
        ))}
      </Box>
      <Section title="Anomalias no período">
        {found.length === 0 ? (
          <Typography color="text.secondary">Nenhuma anomalia nesta célula e neste período.</Typography>
        ) : (
          <Stack component="ul" spacing={0.5} sx={{ listStyle: 'none', p: 0, m: 0 }}>
            {found.map((item) => (
              <li key={item.id}>
                <SeverityLabel severity={item.severity} /> ·{' '}
                <Link component={RouterLink} to={`/anomalias/${item.id}`}>
                  {CLASSIFICATION[item.classification]}
                </Link>{' '}
                · {formatDateTime(item.started_at)} a {formatDateTime(item.ended_at)}
              </li>
            ))}
          </Stack>
        )}
      </Section>
    </>
  )
}
