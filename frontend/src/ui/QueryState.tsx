import type { ReactNode } from 'react'
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material'
import type { UseQueryResult } from '@tanstack/react-query'
import { errorText } from '@/api/client'

export function Loading() {
  return (
    <Box role="status" aria-label="Carregando" sx={{ display: 'grid', placeItems: 'center', p: 6 }}>
      <CircularProgress size={28} />
    </Box>
  )
}

export function QueryError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <Alert
      severity="error"
      sx={{ my: 2 }}
      action={
        <Button color="inherit" size="small" onClick={onRetry}>
          Tentar de novo
        </Button>
      }
    >
      {errorText(error)}
    </Alert>
  )
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <Box sx={{ textAlign: 'center', py: 5, px: 2 }}>
      <Typography fontWeight={600}>{title}</Typography>
      {children && (
        <Typography component="div" color="text.secondary" sx={{ mt: 0.5 }}>
          {children}
        </Typography>
      )}
    </Box>
  )
}

interface Props<T> {
  query: UseQueryResult<T>
  empty?: { when: (data: T) => boolean; show: ReactNode }
  children: (data: T) => ReactNode
}

/** Os quatro estados de uma consulta, iguais em todas as telas. */
export function QueryState<T>({ query, empty, children }: Props<T>) {
  const retry = () => void query.refetch()
  if (query.data === undefined) {
    return query.isError ? <QueryError error={query.error} onRetry={retry} /> : <Loading />
  }
  return (
    <>
      {/* Uma atualização que falha não apaga o que já estava na tela. */}
      {query.isError && <QueryError error={query.error} onRetry={retry} />}
      {empty?.when(query.data) ? empty.show : children(query.data)}
    </>
  )
}
