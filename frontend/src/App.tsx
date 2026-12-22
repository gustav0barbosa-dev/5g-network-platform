import { lazy, useMemo, useState } from 'react'
import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router-dom'
import { CssBaseline, ThemeProvider, useMediaQuery } from '@mui/material'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AnalysisProvider } from '@/analysis/AnalysisContext'
import { ApiError } from '@/api/client'
import { LiveProvider } from '@/api/live'
import { AuthProvider } from '@/auth/AuthProvider'
import { AppLayout } from '@/layout/AppLayout'
import { makeTheme } from '@/theme'
import { Empty } from '@/ui/QueryState'

const OverviewPage = lazy(() => import('@/pages/OverviewPage'))
const MonitoringPage = lazy(() => import('@/pages/MonitoringPage'))
const AnomaliesPage = lazy(() => import('@/pages/AnomaliesPage'))
const AnomalyPage = lazy(() => import('@/pages/AnomalyPage'))
const RiskPage = lazy(() => import('@/pages/RiskPage'))
const IncidentsPage = lazy(() => import('@/pages/IncidentsPage'))
const IncidentPage = lazy(() => import('@/pages/IncidentPage'))

const newQueryClient = () =>
  new QueryClient({
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        // Repetir só ajuda quando a falha é passageira: 4xx seria recusado de novo.
        retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      },
    },
  })
const THEME_KEY = 'network-intelligence.theme'

export default function App() {
  const [queryClient] = useState(newQueryClient)
  const prefersDark = useMediaQuery('(prefers-color-scheme: dark)')
  const [chosen, setChosen] = useState(() => localStorage.getItem(THEME_KEY))
  const dark = chosen ? chosen === 'dark' : prefersDark
  const theme = useMemo(() => makeTheme(dark ? 'dark' : 'light'), [dark])
  const toggle = () => {
    const next = dark ? 'light' : 'dark'
    localStorage.setItem(THEME_KEY, next)
    setChosen(next)
  }

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <LiveProvider>
            <AnalysisProvider>
              <BrowserRouter>
                  <Routes>
                    <Route element={<AppLayout dark={dark} onToggleDark={toggle} />}>
                      <Route index element={<OverviewPage />} />
                      <Route path="monitoramento" element={<MonitoringPage />} />
                      <Route path="anomalias" element={<AnomaliesPage />} />
                      <Route path="anomalias/:id" element={<AnomalyPage />} />
                      <Route path="risco" element={<RiskPage />} />
                      <Route path="incidentes" element={<IncidentsPage />} />
                      <Route path="incidentes/:id" element={<IncidentPage />} />
                      <Route path="login" element={<Navigate to="/" replace />} />
                      <Route
                        path="*"
                        element={
                          <Empty title="Página não encontrada">
                            <Link to="/">Voltar à visão geral</Link>
                          </Empty>
                        }
                      />
                    </Route>
                  </Routes>
              </BrowserRouter>
            </AnalysisProvider>
          </LiveProvider>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>
  )
}
