import type { Classification, IncidentEvent, Severity } from '@/api/types'
import { CLASSIFICATION, INCIDENT_STATUS, SEVERITY, STAGE, formatNumber } from '@/format'

const type = (value: unknown) => CLASSIFICATION[value as Classification].toLowerCase()
const severity = (value: unknown) => SEVERITY[value as Severity].toLowerCase()
const score = (value: unknown) => formatNumber(value as number)

/** Uma linha do histórico, em português. */
export function describeEvent({ event_type, details, from_status, to_status }: IncidentEvent): string {
  switch (event_type) {
    case 'opened':
      return `Aberto por ${type(details.classification)}, risco ${score(details.score)} (${severity(details.severity)})`
    case 'anomaly_added':
      return `Nova anomalia no incidente, risco ${score(details.score)}`
    case 'reclassified':
      return `Reclassificado de ${type(details.from)} para ${type(details.to)}`
    case 'risk_increased':
      return `Risco subiu de ${score(details.from_score)} (${severity(details.from_severity)}) para ${score(details.to_score)} (${severity(details.to_severity)})`
    case 'anomaly_ended':
      return `Fim da anomalia (${STAGE.final.toLowerCase()})`
    case 'status_changed': {
      const change = [from_status, to_status].map((status) => (status ? INCIDENT_STATUS[status] : '—')).join(' → ')
      return typeof details.reason === 'string' ? `${change}: ${details.reason.replace('normal_variation', 'variação normal')}` : change
    }
  }
}
