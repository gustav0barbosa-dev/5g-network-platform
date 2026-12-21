import type { Classification, EventType, IncidentStatus, SessionStatus, Severity } from '@/api/types'

// O tempo dos dados é o da rede simulada, que fica em São Paulo, e não o do navegador.
export const TIME_ZONE = 'America/Sao_Paulo'
const dateTime = new Intl.DateTimeFormat('pt-BR', {
  timeZone: TIME_ZONE,
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})
const shortTime = new Intl.DateTimeFormat('pt-BR', { timeZone: TIME_ZONE, hour: '2-digit', minute: '2-digit' })
const shortDate = new Intl.DateTimeFormat('pt-BR', { timeZone: TIME_ZONE, day: '2-digit', month: '2-digit' })

export const formatDateTime = (value: string | number) => dateTime.format(new Date(value)).replace(',', '')
export const formatTime = (value: string | number) => shortTime.format(new Date(value))
export const formatDate = (value: string | number) => shortDate.format(new Date(value))

export function formatNumber(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return '—'
  return value.toLocaleString('pt-BR', { maximumFractionDigits: digits })
}

export function formatDuration(start: string, end: string): string {
  const minutes = Math.round((Date.parse(end) - Date.parse(start)) / 60000)
  if (minutes < 60) return `${minutes} min`
  const rest = minutes % 60
  return rest ? `${Math.floor(minutes / 60)} h ${rest} min` : `${minutes / 60} h`
}

export const CLASSIFICATION: Record<Classification, string> = {
  congestion: 'Congestionamento',
  interference: 'Interferência',
  backhaul_degradation: 'Degradação de backhaul',
  normal_variation: 'Variação normal',
  outage: 'Queda da célula',
}

export const EVENT_TYPE: Record<EventType, string> = {
  congestion: CLASSIFICATION.congestion,
  interference: CLASSIFICATION.interference,
  backhaul_degradation: CLASSIFICATION.backhaul_degradation,
  outage: CLASSIFICATION.outage,
}

export const SEVERITY: Record<Severity, string> = {
  CRITICAL: 'Crítica',
  HIGH: 'Alta',
  MEDIUM: 'Média',
  LOW: 'Baixa',
}
export const SEVERITIES: Severity[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW']

export const INCIDENT_STATUS: Record<IncidentStatus, string> = {
  OPEN: 'Aberto',
  ACKNOWLEDGED: 'Reconhecido',
  RESOLVED: 'Resolvido',
  DISMISSED: 'Descartado',
}

export const SESSION_STATUS: Record<SessionStatus, string> = {
  REQUESTED: 'Iniciando',
  RUNNING: 'Em andamento',
  STOPPING: 'Parando',
  STOPPED: 'Parada',
  COMPLETED: 'Concluída',
  FAILED: 'Falhou',
}

export const STAGE = { confirmation: 'Confirmação', final: 'Avaliação final' } as const

export const COMPONENTS = {
  deviation: 'Desvio',
  affected_indicators: 'Indicadores afetados',
  persistence: 'Persistência',
  user_impact: 'Impacto nos usuários',
  spread: 'Espalhamento na região',
} as const
export type Component = keyof typeof COMPONENTS
export const COMPONENT_NAMES = Object.keys(COMPONENTS) as Component[]

export const INDICATORS = {
  latency_ms: { label: 'Latência', unit: 'ms' },
  throughput_dl: { label: 'Throughput de descida', unit: 'Mbps' },
  throughput_ul: { label: 'Throughput de subida', unit: 'Mbps' },
  packet_loss: { label: 'Perda de pacotes', unit: '%' },
  prb_utilization: { label: 'Ocupação de PRB', unit: '%' },
  active_connections: { label: 'Conexões ativas', unit: '' },
  sinr: { label: 'SINR', unit: 'dB' },
  rsrp: { label: 'RSRP', unit: 'dBm' },
  handover_success_rate: { label: 'Sucesso de handover', unit: '%' },
  availability: { label: 'Disponibilidade', unit: '%' },
} as const
export type Indicator = keyof typeof INDICATORS
export const INDICATOR_NAMES = Object.keys(INDICATORS) as Indicator[]

export function withUnit(value: number | null | undefined, unit: string, digits = 1): string {
  const text = formatNumber(value, digits)
  if (text === '—' || !unit) return text
  return unit === '%' ? `${text}%` : `${text} ${unit}`
}

/** Nome de uma variável das explicações: deviation_latency_ms vira "Desvio de latência". */
export function variableLabel(name: string): string {
  const indicator = name.replace(/^deviation_/, '')
  if (indicator !== name && indicator in INDICATORS) {
    const { label } = INDICATORS[indicator as Indicator]
    return `Desvio de ${/^[A-Z]{2,}/.test(label) ? label : label.toLowerCase()}`
  }
  const known: Record<string, string> = {
    max_score: 'Pontuação máxima do detector',
    detections: 'Medições detectadas',
    minutes: 'Minutos desde o início',
    rule_strength: 'Força da regra',
  }
  return known[name] ?? name
}
