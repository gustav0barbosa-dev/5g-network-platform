import { useState, type FormEvent } from 'react'
import { Alert, Button, Divider, MenuItem, Stack, TextField, Typography } from '@mui/material'
import { useAnalysis } from '@/analysis/AnalysisContext'
import { errorText } from '@/api/client'
import { isActive, useInject, useStartSession, useStopSession } from '@/api/queries'
import type { EventType, Session } from '@/api/types'
import { useIsOperator } from '@/auth/AuthProvider'
import { EVENT_TYPE, SESSION_STATUS, formatDateTime, formatNumber } from '@/format'
import { Section } from '@/ui/common'

const SPEEDS = [
  { value: 60, label: '60x (1 h em 1 min)' },
  { value: 120, label: '120x (1 h em 30 s)' },
  { value: 300, label: '300x (1 h em 12 s)' },
]
const INTENSITIES = [
  { value: 0.4, label: 'Leve' },
  { value: 0.7, label: 'Moderada' },
  { value: 0.9, label: 'Forte' },
]

export function SimulationPanel({ cellCode }: { cellCode: string | null }) {
  const { lastSession } = useAnalysis()
  const operator = useIsOperator()
  const active = lastSession !== null && isActive(lastSession)
  return (
    <Section title="Simulação ao vivo">
      <Stack spacing={2}>
        {lastSession ? (
          <Progress session={lastSession} />
        ) : (
          <Typography color="text.secondary">Nenhuma simulação foi iniciada pela interface.</Typography>
        )}
        {!operator && <Typography color="text.secondary">Iniciar e injetar exige o papel de operador.</Typography>}
        {operator && !active && <StartForm />}
        {operator && active && (
          <>
            {lastSession.status === 'RUNNING' && <InjectForm session={lastSession} suggested={cellCode} />}
            <StopButton session={lastSession} />
          </>
        )}
      </Stack>
    </Section>
  )
}

function Progress({ session }: { session: Session }) {
  const facts = [
    SESSION_STATUS[session.status],
    `${formatNumber(session.speed)}x`,
    session.data_time && `dados até ${formatDateTime(session.data_time)}`,
    `${session.sent.toLocaleString('pt-BR')} medições enviadas`,
  ].filter(Boolean)
  return (
    <div>
      <Typography data-testid="session-status">
        <strong>{session.name}</strong> · {facts.join(' · ')}
      </Typography>
      {session.message && (
        <Typography variant="body2" color={session.status === 'FAILED' ? 'error' : 'text.secondary'}>
          {session.message}
        </Typography>
      )}
      {isActive(session) && !session.responding && (
        <Alert severity="warning" sx={{ mt: 1 }}>
          O simulador não responde há mais de 30 segundos. Verifique o serviço <code>simulator</code>. Você já pode parar
          esta simulação e iniciar outra.
        </Alert>
      )}
    </div>
  )
}

function StartForm() {
  const [name, setName] = useState('Demonstração')
  const [speed, setSpeed] = useState(60)
  const [hours, setHours] = useState('24')
  const start = useStartSession()
  const { choose } = useAnalysis()
  const submit = (event: FormEvent) => {
    event.preventDefault()
    // Quem inicia quer ver a simulação, e não a análise que estava escolhida.
    start.mutate({ name, speed, hours: Number(hours) }, { onSuccess: () => choose('latest') })
  }
  return (
    <Stack component="form" direction="row" flexWrap="wrap" gap={2} alignItems="center" onSubmit={submit}>
      <TextField
        label="Nome"
        required
        value={name}
        onChange={(event) => setName(event.target.value)}
        inputProps={{ maxLength: 80 }}
      />
      <TextField
        select
        label="Velocidade"
        value={speed}
        onChange={(event) => setSpeed(Number(event.target.value))}
        sx={{ minWidth: 190 }}
      >
        {SPEEDS.map((item) => (
          <MenuItem key={item.value} value={item.value}>
            {item.label}
          </MenuItem>
        ))}
      </TextField>
      <TextField
        label="Horas simuladas"
        type="number"
        required
        value={hours}
        onChange={(event) => setHours(event.target.value)}
        inputProps={{ min: 1, max: 72 }}
        sx={{ width: 150 }}
      />
      <Button type="submit" variant="contained" disabled={start.isPending}>
        Iniciar simulação
      </Button>
      {start.isError && <Alert severity="error">{errorText(start.error)}</Alert>}
    </Stack>
  )
}

function InjectForm({ session, suggested }: { session: Session; suggested: string | null }) {
  const [chosen, setChosen] = useState<string | null>(null)
  const [type, setType] = useState<EventType>('backhaul_degradation')
  const [severity, setSeverity] = useState(0.9)
  const [minutes, setMinutes] = useState('120')
  const inject = useInject()
  // Segue a célula que está nos gráficos, até alguém escolher outra.
  const wanted = chosen ?? suggested
  const cell = wanted && session.cell_codes.includes(wanted) ? wanted : (session.cell_codes[0] ?? '')
  const submit = (event: FormEvent) => {
    event.preventDefault()
    inject.mutate({ id: session.id, cell_code: cell, event_type: type, severity, duration_minutes: Number(minutes) })
  }
  return (
    <>
      <Divider />
      <Stack
        component="form"
        aria-label="Injetar degradação"
        direction="row"
        flexWrap="wrap"
        gap={2}
        alignItems="center"
        onSubmit={submit}
      >
        <TextField
          select
          label="Célula afetada"
          value={cell}
          onChange={(event) => setChosen(event.target.value)}
          sx={{ minWidth: 140 }}
        >
          {session.cell_codes.map((code) => (
            <MenuItem key={code} value={code}>
              {code}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          label="Degradação"
          value={type}
          onChange={(event) => setType(event.target.value as EventType)}
          sx={{ minWidth: 220 }}
        >
          {Object.entries(EVENT_TYPE).map(([value, label]) => (
            <MenuItem key={value} value={value}>
              {label}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          label="Intensidade"
          value={severity}
          onChange={(event) => setSeverity(Number(event.target.value))}
          sx={{ minWidth: 130 }}
        >
          {INTENSITIES.map((item) => (
            <MenuItem key={item.value} value={item.value}>
              {item.label}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          label="Minutos simulados"
          type="number"
          required
          value={minutes}
          onChange={(event) => setMinutes(event.target.value)}
          inputProps={{ min: 10, max: 720, step: 5 }}
          sx={{ width: 160 }}
        />
        <Button type="submit" variant="contained" disabled={inject.isPending || !cell}>
          Injetar degradação
        </Button>
        {inject.isError && <Alert severity="error">{errorText(inject.error)}</Alert>}
        {inject.isSuccess && (
          <Alert severity="success">Pedido enviado ao simulador para {inject.variables.cell_code}.</Alert>
        )}
      </Stack>
    </>
  )
}

function StopButton({ session }: { session: Session }) {
  const stop = useStopSession()
  return (
    <Stack direction="row" gap={2} alignItems="center">
      <Button
        variant="outlined"
        color="inherit"
        disabled={stop.isPending || session.status === 'STOPPING'}
        onClick={() => stop.mutate(session.id)}
      >
        Parar simulação
      </Button>
      {stop.isError && <Alert severity="error">{errorText(stop.error)}</Alert>}
    </Stack>
  )
}
