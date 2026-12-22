import { useState, type FormEvent } from 'react'
import { Link as RouterLink, useParams } from 'react-router-dom'
import {
  Alert,
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Link,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material'
import { errorText } from '@/api/client'
import { useChangeIncident, useIncident } from '@/api/queries'
import type { IncidentDetail, IncidentStatus } from '@/api/types'
import { useIsOperator } from '@/auth/AuthProvider'
import { CLASSIFICATION, formatDateTime, formatDuration, formatNumber } from '@/format'
import { QueryState } from '@/ui/QueryState'
import { IncidentStatusChip, PageHeader, RiskMeter, Section, SeverityLabel } from '@/ui/common'
import { describeEvent } from './incidentEvents'

export default function IncidentPage() {
  const { id = '' } = useParams()
  return <QueryState query={useIncident(id)}>{(incident) => <Detail incident={incident} />}</QueryState>
}

function Detail({ incident }: { incident: IncidentDetail }) {
  return (
    <>
      <PageHeader
        title={`${CLASSIFICATION[incident.classification]} em ${incident.cell_code}`}
        subtitle={
          <Stack direction="row" gap={1.5} alignItems="center" flexWrap="wrap">
            <IncidentStatusChip status={incident.status} />
            <SeverityLabel severity={incident.severity} />
            <span>risco {formatNumber(incident.risk_score)}</span>
            <span>aberto em {formatDateTime(incident.opened_at)}</span>
          </Stack>
        }
        actions={<Actions incident={incident} />}
      />
      <Box
        sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: { xs: 'minmax(0, 1fr)', lg: 'repeat(2, minmax(0, 1fr))' } }}
      >
        <History incident={incident} />
        <Anomalies incident={incident} />
      </Box>
    </>
  )
}

function History({ incident }: { incident: IncidentDetail }) {
  return (
    <Section title="Histórico">
      <Stack component="ol" spacing={1.75} sx={{ listStyle: 'none', p: 0, m: 0 }}>
        {[...incident.events].reverse().map((event) => (
          <Box component="li" key={event.sequence} sx={{ borderLeft: 2, borderColor: 'divider', pl: 1.5 }}>
            <Typography>{describeEvent(event)}</Typography>
            {event.note && <Typography sx={{ whiteSpace: 'pre-wrap' }}>“{event.note}”</Typography>}
            <Typography variant="body2" color="text.secondary">
              {formatDateTime(event.occurred_at)} ·{' '}
              {event.actor === 'operator' ? String(event.details.user ?? 'operador') : 'sistema'}
            </Typography>
          </Box>
        ))}
      </Stack>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
        O sistema registra o horário dos dados simulados. As ações de operador usam a hora real.
      </Typography>
    </Section>
  )
}

function Anomalies({ incident }: { incident: IncidentDetail }) {
  return (
    <Section title="Anomalias">
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Início</TableCell>
              <TableCell>Duração</TableCell>
              <TableCell>Tipo</TableCell>
              <TableCell>Risco</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {incident.anomalies.map((item) => (
              <TableRow key={item.id}>
                <TableCell>
                  <Link component={RouterLink} to={`/anomalias/${item.id}`}>
                    {formatDateTime(item.started_at)}
                  </Link>
                </TableCell>
                <TableCell>{formatDuration(item.started_at, item.ended_at)}</TableCell>
                <TableCell>{CLASSIFICATION[item.classification]}</TableCell>
                <TableCell>
                  <RiskMeter score={item.score} severity={item.severity} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Section>
  )
}

interface Action {
  status: IncidentStatus
  label: string
  from: IncidentStatus[]
}

const ACTIONS: Action[] = [
  { status: 'ACKNOWLEDGED', label: 'Reconhecer', from: ['OPEN'] },
  { status: 'RESOLVED', label: 'Resolver', from: ['OPEN', 'ACKNOWLEDGED'] },
  { status: 'DISMISSED', label: 'Descartar', from: ['OPEN', 'ACKNOWLEDGED'] },
]

function Actions({ incident }: { incident: IncidentDetail }) {
  const operator = useIsOperator()
  // A ação fica guardada depois de fechar: o título não some durante a animação de saída.
  const [action, setAction] = useState<Action>(ACTIONS[0])
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const change = useChangeIncident(incident.id)
  if (!operator) return null

  const start = (item: Action) => {
    setAction(item)
    setNote('')
    setOpen(true)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    change.mutate({ status: action.status, note: note.trim() || undefined }, { onSettled: () => setOpen(false) })
  }
  return (
    <Stack gap={1} alignItems="flex-end">
      <Stack direction="row" gap={1}>
        {ACTIONS.filter((item) => item.from.includes(incident.status)).map((item, index) => (
          <Button key={item.status} variant={index === 0 ? 'contained' : 'outlined'} onClick={() => start(item)}>
            {item.label}
          </Button>
        ))}
      </Stack>
      {change.isError && <Alert severity="error">{errorText(change.error)}</Alert>}
      <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="xs" aria-labelledby="acao-titulo">
        <form onSubmit={submit}>
          <DialogTitle id="acao-titulo">{action.label} incidente</DialogTitle>
          <DialogContent>
            <TextField
              label="Nota (opcional)"
              multiline
              minRows={3}
              fullWidth
              autoFocus
              value={note}
              onChange={(event) => setNote(event.target.value)}
              inputProps={{ maxLength: 2000 }}
              sx={{ mt: 1 }}
            />
          </DialogContent>
          <DialogActions>
            <Button onClick={() => setOpen(false)}>Cancelar</Button>
            <Button type="submit" variant="contained" disabled={change.isPending}>
              Confirmar
            </Button>
          </DialogActions>
        </form>
      </Dialog>
    </Stack>
  )
}
