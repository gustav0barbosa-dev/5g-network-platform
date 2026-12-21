import { Link as RouterLink, useSearchParams } from 'react-router-dom'
import {
  Link,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
} from '@mui/material'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { PAGE_SIZE, useAnomalies } from '@/api/queries'
import type { Classification } from '@/api/types'
import { CLASSIFICATION, formatDateTime, formatDuration } from '@/format'
import { Empty, QueryState } from '@/ui/QueryState'
import { PageHeader, Pager, RiskMeter, Section, SeverityLabel } from '@/ui/common'

const SCORES = [
  { value: '', label: 'Qualquer' },
  { value: '25', label: '25 ou mais' },
  { value: '50', label: '50 ou mais' },
  { value: '75', label: '75 ou mais' },
]

export default function AnomaliesPage() {
  const { analysisId } = useAnalysis()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('pagina') ?? 0)
  const type = params.get('tipo') ?? ''
  const score = params.get('risco') ?? ''
  const set = (name: string, value: string) =>
    setParams(
      (previous) => {
        if (name !== 'pagina') previous.delete('pagina') // outro filtro começa da primeira página
        if (value) previous.set(name, value)
        else previous.delete(name)
        return previous
      },
      { replace: true },
    )
  const query = useAnomalies({
    analysisId,
    classification: (type || undefined) as Classification | undefined,
    minScore: score ? Number(score) : undefined,
    offset: page * PAGE_SIZE,
  })
  const none = <Empty title="Nenhuma anomalia">Nada foi detectado com estes filtros nesta análise.</Empty>

  return (
    <>
      <PageHeader title="Anomalias" subtitle="Alertas do detector, com a classe e o risco da avaliação mais recente" />
      <Stack direction="row" flexWrap="wrap" gap={2} sx={{ mb: 2.5 }} role="group" aria-label="Filtros">
        <TextField
          select
          label="Tipo"
          value={type}
          onChange={(event) => set('tipo', event.target.value)}
          sx={{ minWidth: 220 }}
        >
          <MenuItem value="">Todos</MenuItem>
          {Object.entries(CLASSIFICATION).map(([value, label]) => (
            <MenuItem key={value} value={value}>
              {label}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          label="Risco"
          value={score}
          onChange={(event) => set('risco', event.target.value)}
          sx={{ minWidth: 150 }}
        >
          {SCORES.map((item) => (
            <MenuItem key={item.value} value={item.value}>
              {item.label}
            </MenuItem>
          ))}
        </TextField>
      </Stack>
      <Section title="Lista">
        {analysisId === null ? (
          none
        ) : (
          <QueryState query={query} empty={{ when: (items) => items.length === 0, show: none }}>
            {(items) => (
              <>
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Célula</TableCell>
                        <TableCell>Tipo</TableCell>
                        <TableCell>Início</TableCell>
                        <TableCell>Duração</TableCell>
                        <TableCell>Severidade</TableCell>
                        <TableCell>Risco</TableCell>
                        <TableCell>Incidente</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {items.slice(0, PAGE_SIZE).map((item) => (
                        <TableRow key={item.id} hover>
                          <TableCell>
                            <Link component={RouterLink} to={`/anomalias/${item.id}`}>
                              {item.cell_code}
                            </Link>
                          </TableCell>
                          <TableCell>{CLASSIFICATION[item.classification]}</TableCell>
                          <TableCell>{formatDateTime(item.started_at)}</TableCell>
                          <TableCell>{formatDuration(item.started_at, item.ended_at)}</TableCell>
                          <TableCell>
                            <SeverityLabel severity={item.severity} />
                          </TableCell>
                          <TableCell>
                            <RiskMeter score={item.score} severity={item.severity} />
                          </TableCell>
                          <TableCell>
                            {item.incident_id ? (
                              <Link component={RouterLink} to={`/incidentes/${item.incident_id}`}>
                                Abrir
                              </Link>
                            ) : (
                              '—'
                            )}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
                <Pager
                  page={page}
                  hasNext={items.length > PAGE_SIZE}
                  onChange={(next) => set('pagina', next ? String(next) : '')}
                />
              </>
            )}
          </QueryState>
        )}
      </Section>
    </>
  )
}
