import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from './client'
import { usePolling } from './live'
import type { Bucket, Classification, IncidentStatus, InjectionCreate, SessionCreate, Severity } from './types'

export const PAGE_SIZE = 25
const ACTIVE_SESSION = ['REQUESTED', 'RUNNING', 'STOPPING']

export function isActive(session: { status: string } | undefined): boolean {
  return session !== undefined && ACTIVE_SESSION.includes(session.status)
}

export function useAnalyses() {
  return useQuery({
    queryKey: ['analyses'],
    queryFn: () => unwrap(api.GET('/api/v1/analyses', { params: { query: { limit: 50 } } })),
    refetchInterval: usePolling(),
  })
}

export function useSessions() {
  return useQuery({
    queryKey: ['sessions'],
    queryFn: () => unwrap(api.GET('/api/v1/simulation-sessions', { params: { query: { limit: 20 } } })),
    // O andamento de uma simulação não gera eventos: enquanto houver uma ativa, consulta a cada 2 s.
    refetchInterval: (query) => (query.state.data?.some(isActive) ? 2000 : 10000),
  })
}

export function useOverview(analysisId: string | null) {
  return useQuery({
    queryKey: ['overview', analysisId],
    queryFn: () =>
      unwrap(api.GET('/api/v1/overview', { params: { query: { analysis_run_id: analysisId ?? undefined } } })),
    refetchInterval: usePolling(),
    placeholderData: keepPreviousData,
  })
}

export function useRiskSummary(analysisId: string | null) {
  return useQuery({
    queryKey: ['risk', analysisId],
    queryFn: () =>
      unwrap(api.GET('/api/v1/risk-summary', { params: { query: { analysis_run_id: analysisId! } } })),
    enabled: analysisId !== null,
    refetchInterval: usePolling(),
  })
}

export function useRegions() {
  return useQuery({ queryKey: ['regions'], queryFn: () => unwrap(api.GET('/api/v1/regions')) })
}

export function useCells(regionId: string | null) {
  return useQuery({
    queryKey: ['cells', regionId],
    queryFn: () =>
      unwrap(api.GET('/api/v1/cells', { params: { query: { region_id: regionId!, limit: 500 } } })),
    enabled: regionId !== null,
  })
}

export interface SeriesFilter {
  cellId: string | null
  analysisId: string | null
  simulationId: string | null
  hours: number
  bucket: Bucket
  end: string | null
  refresh?: boolean
}

export function useSeries({ cellId, analysisId, simulationId, hours, bucket, end, refresh }: SeriesFilter) {
  return useQuery({
    queryKey: ['series', cellId, analysisId, simulationId, hours, bucket, end],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/metrics/series', {
          params: {
            query: {
              cell_id: cellId!,
              analysis_run_id: analysisId ?? undefined,
              simulation_run_id: simulationId ?? undefined,
              hours,
              bucket,
              end: end ?? undefined,
            },
          },
        }),
      ),
    enabled: cellId !== null,
    refetchInterval: refresh ? 2000 : false,
    placeholderData: (previous) => (previous?.cell_id === cellId ? previous : undefined),
  })
}

export interface AnomalyFilter {
  analysisId: string | null
  cellId?: string
  classification?: Classification
  minScore?: number
  start?: string
  end?: string
  limit?: number
  offset?: number
}

export function useAnomalies(filter: AnomalyFilter, enabled = true) {
  return useQuery({
    queryKey: ['anomalies', filter],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/anomalies', {
          params: {
            query: {
              analysis_run_id: filter.analysisId!,
              cell_id: filter.cellId,
              classification: filter.classification,
              min_score: filter.minScore,
              start: filter.start,
              end: filter.end,
              limit: filter.limit ?? PAGE_SIZE + 1,
              offset: filter.offset ?? 0,
            },
          },
        }),
      ),
    enabled: enabled && filter.analysisId !== null,
    refetchInterval: usePolling(),
    placeholderData: keepPreviousData,
  })
}

export function useAnomaly(id: string) {
  return useQuery({
    queryKey: ['anomaly', id],
    queryFn: () => unwrap(api.GET('/api/v1/anomalies/{anomaly_id}', { params: { path: { anomaly_id: id } } })),
    refetchInterval: usePolling(),
  })
}

export interface IncidentFilter {
  analysisId: string | null
  status?: IncidentStatus
  severity?: Severity
  limit?: number
  offset?: number
}

export function useIncidents(filter: IncidentFilter) {
  return useQuery({
    queryKey: ['incidents', filter],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/incidents', {
          params: {
            query: {
              analysis_run_id: filter.analysisId!,
              status: filter.status,
              severity: filter.severity,
              limit: filter.limit ?? PAGE_SIZE + 1,
              offset: filter.offset ?? 0,
            },
          },
        }),
      ),
    enabled: filter.analysisId !== null,
    refetchInterval: usePolling(),
    placeholderData: keepPreviousData,
  })
}

export function useIncident(id: string) {
  return useQuery({
    queryKey: ['incident', id],
    queryFn: () => unwrap(api.GET('/api/v1/incidents/{incident_id}', { params: { path: { incident_id: id } } })),
    refetchInterval: usePolling(),
  })
}

export function useChangeIncident(id: string) {
  const queries = useQueryClient()
  return useMutation({
    mutationFn: (body: { status: IncidentStatus; note?: string }) =>
      unwrap(
        api.PATCH('/api/v1/incidents/{incident_id}/status', { params: { path: { incident_id: id } }, body }),
      ),
    // Também no erro: 409 quer dizer que outro operador mudou o incidente antes.
    onSettled: () => {
      for (const key of ['incident', 'incidents', 'overview']) void queries.invalidateQueries({ queryKey: [key] })
    },
  })
}

function useSessionMutation<T, R>(call: (input: T) => Promise<R>) {
  const queries = useQueryClient()
  return useMutation({
    mutationFn: call,
    onSettled: () => queries.invalidateQueries({ queryKey: ['sessions'] }),
  })
}

export function useStartSession() {
  return useSessionMutation((body: SessionCreate) => unwrap(api.POST('/api/v1/simulation-sessions', { body })))
}

export function useStopSession() {
  return useSessionMutation((id: string) =>
    unwrap(api.POST('/api/v1/simulation-sessions/{session_id}/stop', { params: { path: { session_id: id } } })),
  )
}

export function useInject() {
  return useSessionMutation(({ id, ...body }: InjectionCreate & { id: string }) =>
    unwrap(
      api.POST('/api/v1/simulation-sessions/{session_id}/injections', {
        params: { path: { session_id: id } },
        body,
      }),
    ),
  )
}
