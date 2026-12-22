import { describe, expect, it } from 'vitest'
import { parseEvents } from './sse'

describe('parseEvents', () => {
  it('separa eventos completos e guarda o pedaço incompleto', () => {
    const { events, rest } = parseEvents('event: alert\ndata: {"id":"a"}\n\nevent: incident\ndata: {"id"')
    expect(events).toEqual([{ name: 'alert', data: { id: 'a' } }])
    expect(rest).toBe('event: incident\ndata: {"id"')
  })

  it('continua do pedaço guardado', () => {
    const first = parseEvents('event: ready\ndata: {}')
    expect(first.events).toEqual([])
    expect(parseEvents(first.rest + '\n\n').events).toEqual([{ name: 'ready', data: {} }])
  })

  it('ignora comentários de manutenção da conexão', () => {
    expect(parseEvents(': ping\n\n')).toEqual({ events: [], rest: '' })
  })

  it('aceita quebras de linha do Windows', () => {
    expect(parseEvents('event: ready\r\ndata: {}\r\n\r\n').events).toHaveLength(1)
  })
})
