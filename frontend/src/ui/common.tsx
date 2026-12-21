import type { ReactNode } from 'react'
import { Box, Button, Chip, Paper, Stack, Typography } from '@mui/material'
import type { IncidentStatus, Severity } from '@/api/types'
import { INCIDENT_STATUS, SEVERITY, formatNumber } from '@/format'
import { SEVERITY_COLOR } from '@/theme'

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <Stack direction="row" justifyContent="space-between" alignItems="flex-start" flexWrap="wrap" gap={2} sx={{ mb: 3 }}>
      <div>
        <Typography component="h1" variant="h5">
          {title}
        </Typography>
        {subtitle && (
          <Typography component="div" color="text.secondary">
            {subtitle}
          </Typography>
        )}
      </div>
      {actions}
    </Stack>
  )
}

export function Section({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <Paper component="section" variant="outlined" aria-label={title} sx={{ p: 2.5, minWidth: 0 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="center" gap={1} sx={{ mb: 1.5 }}>
        <Typography component="h2" variant="h6">
          {title}
        </Typography>
        {aside}
      </Stack>
      {children}
    </Paper>
  )
}

export function StatTile({ label, value, hint }: { label: string; value: ReactNode; hint?: ReactNode }) {
  return (
    <Paper variant="outlined" sx={{ p: 2.5 }} role="group" aria-label={label}>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography component="p" sx={{ fontSize: 30, fontWeight: 600, lineHeight: 1.3 }}>
        {value}
      </Typography>
      {hint && (
        <Typography component="div" variant="body2" color="text.secondary">
          {hint}
        </Typography>
      )}
    </Paper>
  )
}

export function SeverityDot({ severity }: { severity: Severity }) {
  return (
    <Box
      component="span"
      aria-hidden
      sx={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', bgcolor: SEVERITY_COLOR[severity] }}
    />
  )
}

export function SeverityLabel({ severity }: { severity: Severity }) {
  return (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.75, whiteSpace: 'nowrap' }}>
      <SeverityDot severity={severity} />
      {SEVERITY[severity]}
    </Box>
  )
}

const FILLED: IncidentStatus[] = ['OPEN', 'ACKNOWLEDGED']

export function IncidentStatusChip({ status }: { status: IncidentStatus }) {
  return (
    <Chip
      size="small"
      label={INCIDENT_STATUS[status]}
      color={status === 'OPEN' ? 'primary' : 'default'}
      variant={FILLED.includes(status) ? 'filled' : 'outlined'}
    />
  )
}

/** Score de 0 a 100, com a barra ao lado do número. */
export function RiskMeter({ score, severity }: { score: number | null; severity?: Severity }) {
  if (score === null) return <span>—</span>
  return (
    <Stack direction="row" alignItems="center" gap={1} sx={{ minWidth: 110 }}>
      <Box component="span" sx={{ width: 36, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>
        {formatNumber(score)}
      </Box>
      <Box aria-hidden sx={{ flex: 1, height: 6, borderRadius: 3, bgcolor: 'action.hover', minWidth: 48 }}>
        <Box
          sx={{
            height: 6,
            borderRadius: 3,
            width: `${score}%`,
            bgcolor: SEVERITY_COLOR[severity ?? severityOf(score)],
          }}
        />
      </Box>
    </Stack>
  )
}

/** Só para a cor de médias: a severidade de uma anomalia ou incidente vem sempre da API. */
function severityOf(score: number): Severity {
  if (score >= 75) return 'CRITICAL'
  if (score >= 50) return 'HIGH'
  return score >= 25 ? 'MEDIUM' : 'LOW'
}

export function Pager({ page, hasNext, onChange }: { page: number; hasNext: boolean; onChange: (page: number) => void }) {
  if (page === 0 && !hasNext) return null
  return (
    <Stack component="nav" aria-label="Paginação" direction="row" justifyContent="flex-end" alignItems="center" gap={1} sx={{ mt: 1.5 }}>
      <Button size="small" disabled={page === 0} onClick={() => onChange(page - 1)}>
        Anterior
      </Button>
      <Typography variant="body2" color="text.secondary">
        Página {page + 1}
      </Typography>
      <Button size="small" disabled={!hasNext} onClick={() => onChange(page + 1)}>
        Próxima
      </Button>
    </Stack>
  )
}
