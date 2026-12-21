// O token fica em sessionStorage: some ao fechar a aba e não é enviado sozinho em requisições de outros sites.
const KEY = 'network-intelligence.token'
const listeners = new Set<() => void>()

export function getToken(): string | null {
  return sessionStorage.getItem(KEY)
}

export function setToken(token: string | null): void {
  if (token === getToken()) return
  if (token === null) sessionStorage.removeItem(KEY)
  else sessionStorage.setItem(KEY, token)
  listeners.forEach((listener) => listener())
}

export function subscribeToken(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
