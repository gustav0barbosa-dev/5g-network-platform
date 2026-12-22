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
import { PAGE_SIZE, useIncidents } from '@/api/queries'
import type { IncidentStatus, Severity } from '@/api/types'
import { CLASSIFICATION, INCIDENT_STATUS, SEVERITIES, SEVERITY, formatDateTime } from '@/format'
import { Empty, QueryState } from '@/ui/QueryState'
import { IncidentStatusChip, PageHeader, Pager, RiskMeter, Section, SeverityLabel } from '@/ui/common'

export default function IncidentsPage() {
  const { analysisId } = useAnalysis()
  const [params, setParams] = useSearchParams()
  const page = Number(params.get('pagina') ?? 0)
  // Sem escolha no endereço, a fila mostra o que espera resposta.
  const status = params.get('status') ?? 'OPEN'
  const severity = params.get('severidade') ?? ''
  const set = (name: string, value: string | null) =>
    setParams(
      (previous) => {
        if (name !== 'pagina') previous.delete('pagina')
        if (value === null) previous.delete(name)
        else previous.set(name, value)
        return previous
      },
      { replace: true },
    )
  const query = useIncidents({
    analysisId,
    status: status === 'todos' ? undefined : (status as IncidentStatus),
    severity: (severity || undefined) as Severity | undefined,
    offset: page * PAGE_SIZE,
  })
  const none = <Empty title="Nenhum incidente">Não há incidentes com estes filtros nesta análise.</Empty>

  return (
    <>
      <PageHeader title="Incidentes" subtitle="Fila de trabalho, do maior risco para o menor" />
      <Stack direction="row" flexWrap="wrap" gap={2} sx={{ mb: 2.5 }} role="group" aria-label="Filtros">
        <TextField
          select
          label="Status"
          value={status}
          onChange={(event) => set('status', event.target.value)}
          sx={{ minWidth: 160 }}
        >
          <MenuItem value="todos">Todos</MenuItem>
          {Object.entries(INCIDENT_STATUS).map(([value, label]) => (
            <MenuItem key={value} value={value}>
              {label}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          label="Severidade"
          value={severity}
          onChange={(event) => set('severidade', event.target.value || null)}
          sx={{ minWidth: 160 }}
        >
          <MenuItem value="">Todas</MenuItem>
          {SEVERITIES.map((value) => (
            <MenuItem key={value} value={value}>
              {SEVERITY[value]}
            </MenuItem>
          ))}
        </TextField>
      </Stack>
      <Section title="Fila">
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
                        <TableCell>Problema</TableCell>
                        <TableCell>Severidade</TableCell>
                        <TableCell>Risco</TableCell>
                        <TableCell>Aberto em</TableCell>
                        <TableCell>Status</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {items.slice(0, PAGE_SIZE).map((item) => (
                        <TableRow key={item.id} hover>
                          <TableCell>
                            <Link component={RouterLink} to={`/incidentes/${item.id}`}>
                              {item.cell_code}
                            </Link>
                          </TableCell>
                          <TableCell>{CLASSIFICATION[item.classification]}</TableCell>
                          <TableCell>
                            <SeverityLabel severity={item.severity} />
                          </TableCell>
                          <TableCell>
                            <RiskMeter score={item.risk_score} severity={item.severity} />
                          </TableCell>
                          <TableCell>{formatDateTime(item.opened_at)}</TableCell>
                          <TableCell>
                            <IncidentStatusChip status={item.status} />
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
                <Pager
                  page={page}
                  hasNext={items.length > PAGE_SIZE}
                  onChange={(next) => set('pagina', next ? String(next) : null)}
                />
              </>
            )}
          </QueryState>
        )}
      </Section>
    </>
  )
}
