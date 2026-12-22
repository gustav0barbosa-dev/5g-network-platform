import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { getToken, setToken } from '@/auth/token'
import { ApiError } from './client'
import { readEvents, type ServerEvent } from './sse'

export interface IncidentNotice {
  id: string
  cell_code: string
  classification: string
  severity: string
  is_new: boolean
}

interface Live {
  connected: boolean
  notice: IncidentNotice | null
  dismiss: () => void
}

const LiveContext = createContext<Live>({ connected: false, notice: null, dismiss: () => undefined })

/** Consultas que um alerta ou incidente novo deixa desatualizadas. */
const AFFECTED = ['overview', 'incidents', 'incident', 'anomalies', 'anomaly', 'risk', 'analyses', 'sessions']
const RETRY_MS = [1000, 2000, 5000, 10000]
const GROUP_MS = 300
export const POLL_MS = 5000

/** Mantém /events aberto. Enquanto estiver fora, usePolling faz as telas consultarem de tempos em tempos. */
export function LiveProvider({ children }: { children: ReactNode }) {
  const queries = useQueryClient()
  const [connected, setConnected] = useState(false)
  const [notice, setNotice] = useState<IncidentNotice | null>(null)
  const pending = useRef<ReturnType<typeof setTimeout>>(undefined)

  useEffect(() => {
    const controller = new AbortController()
    const refresh = () => {
      // Vários eventos seguidos viram uma atualização só.
      clearTimeout(pending.current)
      pending.current = setTimeout(() => {
        for (const key of AFFECTED) void queries.invalidateQueries({ queryKey: [key] })
      }, GROUP_MS)
    }
    const onEvent = (event: ServerEvent) => {
      if (event.name === 'ready') setConnected(true)
      if (event.name === 'incident') {
        const incident = event.data as IncidentNotice
        if (incident.is_new) setNotice(incident)
      }
      refresh() // também ao reconectar: algo pode ter mudado no intervalo
    }
    const run = async () => {
      for (let attempt = 0; !controller.signal.aborted; attempt += 1) {
        const token = getToken()
        if (!token) return
        try {
          await readEvents(token, controller.signal, (event) => {
            attempt = 0
            onEvent(event)
          })
        } catch (error) {
          if (controller.signal.aborted) return
          if (error instanceof ApiError && error.status === 401) setToken(null)
        }
        setConnected(false)
        await wait(RETRY_MS[Math.min(attempt, RETRY_MS.length - 1)], controller.signal)
      }
    }
    void run()
    return () => {
      controller.abort()
      clearTimeout(pending.current)
    }
  }, [queries])

  return (
    <LiveContext.Provider value={{ connected, notice, dismiss: () => setNotice(null) }}>
      {children}
    </LiveContext.Provider>
  )
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => {
      clearTimeout(timer)
      resolve()
    })
  })
}

// eslint-disable-next-line react-refresh/only-export-components
export function useLive(): Live {
  return useContext(LiveContext)
}

/** Intervalo de consulta: nenhum com os eventos ao vivo, alguns segundos sem eles. */
// eslint-disable-next-line react-refresh/only-export-components
export function usePolling(): number | false {
  return useLive().connected ? false : POLL_MS
}
