import { Link as RouterLink } from 'react-router-dom'
import { Box, Link, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow } from '@mui/material'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { useIncidents, useOverview } from '@/api/queries'
import type { Overview } from '@/api/types'
import { CLASSIFICATION, SEVERITIES, formatDateTime, formatNumber } from '@/format'
import { Empty, QueryState } from '@/ui/QueryState'
import { IncidentStatusChip, PageHeader, RiskMeter, Section, SeverityLabel, StatTile } from '@/ui/common'

export default function OverviewPage() {
  const { analysisId, analysis, liveSession } = useAnalysis()
  const overview = useOverview(analysisId)
  const subtitle = liveSession
    ? `Simulação ao vivo “${liveSession.name}”`
    : analysis
      ? `Análise de ${formatDateTime(analysis.started_at)} a ${formatDateTime(analysis.ended_at)}`
      : 'Nenhuma análise registrada'
  return (
    <>
      <PageHeader title="Visão geral" subtitle={subtitle} />
      <QueryState
        query={overview}
        empty={{
          when: (data) => data.cells.total === 0,
          show: (
            <Empty title="Nenhuma célula cadastrada">
              <Link component={RouterLink} to="/monitoramento">
                Inicie uma simulação
              </Link>{' '}
              para criar a rede.
            </Empty>
          ),
        }}
      >
        {(data) => (
          <Stack spacing={2.5}>
            <Tiles data={data} />
            <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: 'repeat(2, minmax(0, 1fr))' } }}>
              <Regions data={data} />
              <TopIncidents analysisId={analysisId} />
            </Box>
          </Stack>
        )}
      </QueryState>
    </>
  )
}

function Tiles({ data }: { data: Overview }) {
  const { cells } = data
  const others = [
    [cells.attention, 'em atenção'],
    [cells.critical, 'críticas'],
    [cells.offline, 'fora do ar'],
  ] as const
  return (
    <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))' }}>
      <StatTile
        label="Incidentes ativos"
        value={data.active_incidents}
        hint={`${data.incidents_by_status.ACKNOWLEDGED} reconhecidos, ${data.incidents_by_status.OPEN} sem resposta`}
      />
      <StatTile
        label="Risco médio dos ativos"
        value={formatNumber(data.average_risk)}
        hint={data.average_risk === null ? 'Sem incidentes ativos' : 'De 0 a 100'}
      />
      <StatTile
        label="Críticos ou altos"
        value={data.active_by_severity.CRITICAL + data.active_by_severity.HIGH}
        hint={
          <Stack direction="row" flexWrap="wrap" columnGap={1.5}>
            {SEVERITIES.map((severity) => (
              <span key={severity}>
                <SeverityLabel severity={severity} /> {data.active_by_severity[severity]}
              </span>
            ))}
          </Stack>
        }
      />
      <StatTile
        label="Células no cadastro"
        value={cells.total}
        hint={[`${cells.online} on-line`, ...others.filter(([n]) => n > 0).map(([n, text]) => `${n} ${text}`)].join(', ')}
      />
    </Box>
  )
}

function Regions({ data }: { data: Overview }) {
  return (
    <Section title="Regiões">
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Região</TableCell>
              <TableCell align="right">Células</TableCell>
              <TableCell align="right">Incidentes ativos</TableCell>
              <TableCell>Risco médio</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {data.regions.map(({ region, ...item }) => (
              <TableRow key={region.id}>
                <TableCell>
                  <Link component={RouterLink} to={`/monitoramento?regiao=${region.id}`}>
                    {region.name}/{region.state}
                  </Link>
                </TableCell>
                <TableCell align="right">{item.cells}</TableCell>
                <TableCell align="right">{item.active_incidents}</TableCell>
                <TableCell>
                  <RiskMeter score={item.average_risk} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Section>
  )
}

function TopIncidents({ analysisId }: { analysisId: string | null }) {
  const incidents = useIncidents({ analysisId, status: 'OPEN', limit: 6 })
  const none = <Empty title="Nenhum incidente aberto">A rede está dentro do esperado.</Empty>
  return (
    <Section
      title="Abertos de maior risco"
      aside={
        <Link component={RouterLink} to="/incidentes">
          Ver todos
        </Link>
      }
    >
      {analysisId === null ? (
        none
      ) : (
        <QueryState query={incidents} empty={{ when: (items) => items.length === 0, show: none }}>
          {(items) => (
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Célula</TableCell>
                    <TableCell>Problema</TableCell>
                    <TableCell>Risco</TableCell>
                    <TableCell>Status</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {items.map((item) => (
                    <TableRow key={item.id}>
                      <TableCell>
                        <Link component={RouterLink} to={`/incidentes/${item.id}`}>
                          {item.cell_code}
                        </Link>
                      </TableCell>
                      <TableCell>{CLASSIFICATION[item.classification]}</TableCell>
                      <TableCell>
                        <RiskMeter score={item.risk_score} severity={item.severity} />
                      </TableCell>
                      <TableCell>
                        <IncidentStatusChip status={item.status} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </QueryState>
      )}
    </Section>
  )
}
