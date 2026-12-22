import { API_BASE, ApiError } from './client'

export interface ServerEvent {
  name: string
  data: unknown
}

/** Separa os eventos completos do texto recebido. O resto fica para o próximo pedaço. */
export function parseEvents(buffer: string): { events: ServerEvent[]; rest: string } {
  const blocks = buffer.replaceAll('\r\n', '\n').split('\n\n')
  const rest = blocks.pop() ?? ''
  const events: ServerEvent[] = []
  for (const block of blocks) {
    let name = 'message'
    const data: string[] = []
    for (const line of block.split('\n')) {
      if (line.startsWith('event:')) name = line.slice(6).trim()
      else if (line.startsWith('data:')) data.push(line.slice(5).trim())
    }
    if (data.length > 0) events.push({ name, data: JSON.parse(data.join('\n')) })
  }
  return { events, rest }
}

/** Lê /events até o fim. Usa fetch porque o EventSource do navegador não envia o token no cabeçalho. */
export async function readEvents(
  token: string,
  signal: AbortSignal,
  onEvent: (event: ServerEvent) => void,
): Promise<void> {
  const response = await fetch(`${API_BASE}/events`, {
    headers: { Authorization: `Bearer ${token}`, Accept: 'text/event-stream' },
    signal,
  })
  if (!response.ok || !response.body) {
    throw new ApiError(response.status, 'http_error', 'Eventos ao vivo indisponíveis')
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return
    const parsed = parseEvents(buffer + value)
    buffer = parsed.rest
    parsed.events.forEach(onEvent)
  }
}
