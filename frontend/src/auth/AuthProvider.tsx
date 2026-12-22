import { createContext, useContext, useEffect, useSyncExternalStore, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { User } from '@/api/types'
import { Loading, QueryError } from '@/ui/QueryState'
import { LoginPage } from './LoginPage'
import { getToken, setToken, subscribeToken } from './token'

const UserContext = createContext<User | null>(null)

/** Só mostra a aplicação para quem entrou. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const token = useSyncExternalStore(subscribeToken, getToken)
  const queries = useQueryClient()
  const me = useQuery({
    queryKey: ['me', token],
    queryFn: () => unwrap(api.GET('/api/v1/auth/me')),
    enabled: token !== null,
    staleTime: Infinity,
  })
  useEffect(() => {
    if (token === null) queries.clear() // os dados de um usuário não ficam para o próximo
  }, [token, queries])

  if (token === null) return <LoginPage />
  if (me.isPending) return <Loading />
  if (me.isError) return <QueryError error={me.error} onRetry={() => void me.refetch()} />
  return <UserContext.Provider value={me.data}>{children}</UserContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useUser(): User {
  const user = useContext(UserContext)
  if (!user) throw new Error('useUser fora do AuthProvider')
  return user
}

// eslint-disable-next-line react-refresh/only-export-components
export function useIsOperator(): boolean {
  return useUser().role === 'operator'
}

// eslint-disable-next-line react-refresh/only-export-components
export function logout(): void {
  setToken(null)
}
