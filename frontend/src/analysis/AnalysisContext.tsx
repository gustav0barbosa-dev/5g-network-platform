import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { isActive, useAnalyses, useSessions } from '@/api/queries'
import type { Analysis, Session } from '@/api/types'

const LATEST = 'latest'
const KEY = 'network-intelligence.analysis'

interface Selection {
  /** Nulo quando não há análise, ou quando a simulação ao vivo ainda não teve alerta. */
  analysisId: string | null
  simulationId: string | null
  analysis: Analysis | null
  /** A simulação ao vivo, quando é dela que a tela mostra os dados. */
  liveSession: Session | null
  /** A última sessão pedida, ativa ou não. */
  lastSession: Session | null
  analyses: Analysis[]
  choice: string
  choose: (choice: string) => void
  loading: boolean
  error: unknown
  retry: () => void
}

const AnalysisContext = createContext<Selection | null>(null)

/** De que análise as telas falam. "Mais recente" acompanha a simulação ao vivo desde o início dela. */
export function AnalysisProvider({ children }: { children: ReactNode }) {
  const analyses = useAnalyses()
  const sessions = useSessions()
  const [choice, setChoice] = useState(() => sessionStorage.getItem(KEY) ?? LATEST)

  // Uma simulação pode criar regiões e células: o cadastro consultado antes dela ficou velho.
  const queries = useQueryClient()
  const newestRun = sessions.data?.[0]?.simulation_run_id
  useEffect(() => {
    if (!newestRun) return
    for (const key of ['regions', 'cells', 'overview']) void queries.invalidateQueries({ queryKey: [key] })
  }, [newestRun, queries])

  const value = useMemo<Selection>(() => {
    const list = analyses.data ?? []
    const last = sessions.data?.[0] ?? null
    const pinned = choice === LATEST ? null : (list.find((item) => item.id === choice) ?? null)
    let analysisId: string | null = pinned?.id ?? list[0]?.id ?? null
    let simulationId: string | null = pinned?.simulation_run_id ?? list[0]?.simulation_run_id ?? null
    // Uma simulação só ganha análise no primeiro alerta. Até lá, mostrar a análise anterior enganaria.
    const newest = last?.simulation_run_id && (isActive(last) || !list[0] || last.created_at > list[0].created_at)
    if (!pinned && last && newest) {
      analysisId = last.analysis_run_id
      simulationId = last.simulation_run_id
    }
    const showsLast = last?.simulation_run_id != null && last.simulation_run_id === simulationId
    return {
      analysisId,
      simulationId,
      analysis: list.find((item) => item.id === analysisId) ?? null,
      liveSession: showsLast && isActive(last) ? last : null,
      lastSession: last,
      analyses: list,
      choice: pinned ? choice : LATEST,
      choose: (next) => {
        sessionStorage.setItem(KEY, next)
        setChoice(next)
      },
      loading: analyses.isPending || sessions.isPending,
      error: analyses.data && sessions.data ? null : (analyses.error ?? sessions.error),
      retry: () => {
        void analyses.refetch()
        void sessions.refetch()
      },
    }
  }, [analyses, sessions, choice])

  return <AnalysisContext.Provider value={value}>{children}</AnalysisContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAnalysis(): Selection {
  const value = useContext(AnalysisContext)
  if (!value) throw new Error('useAnalysis fora do AnalysisProvider')
  return value
}
