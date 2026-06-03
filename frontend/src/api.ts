import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, {
    ...options,
    headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
  })
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    const detail: unknown = payload?.detail
    const message = typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map((issue) => {
          const field = Array.isArray(issue.loc) ? issue.loc.at(-1) : undefined
          return (field && field !== 'body' ? field + ': ' : '') + issue.msg
        }).join('; ')
      : 'Request failed (' + response.status + ')'
    throw new ApiError(response.status, message)
  }
  return response.status === 204 ? undefined as T : response.json() as Promise<T>
}

export const json = (method: string, data?: unknown): RequestInit => ({
  method, body: data === undefined ? undefined : JSON.stringify(data),
})

export function useData<T>(key: readonly unknown[], path: string, enabled = true) {
  return useQuery({
    queryKey: key, queryFn: ({ signal }) => api<T>(path, { signal }), enabled,
    refetchInterval: enabled ? 30_000 : false,
  })
}

export function socketUrl(path: string) {
  return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/api' + path
}

export function useLiveUpdates() {
  const cache = useQueryClient()
  useEffect(() => {
    let socket: WebSocket | undefined
    let timer: number | undefined
    let stopped = false
    let attempts = 0
    function connect() {
      socket = new WebSocket(socketUrl('/events'))
      socket.onmessage = ({ data }) => {
        if (data === 'ready') {
          attempts = 0
          void cache.invalidateQueries()
        } else if (data === 'infrastructure') {
          for (const key of ['targets', 'samples', 'incidents', 'overview']) {
            void cache.invalidateQueries({ queryKey: [key] })
          }
        } else if (typeof data === 'string' && data.startsWith('hook:')) {
          const id = data.slice(5)
          void cache.invalidateQueries({ queryKey: ['activity'] })
          void cache.invalidateQueries({ queryKey: ['captures', id] })
          void cache.invalidateQueries({ queryKey: ['capture', id] })
        }
      }
      socket.onclose = () => {
        if (!stopped) timer = window.setTimeout(connect, Math.min(30_000, 1000 * 2 ** attempts++))
      }
    }
    connect()
    return () => {
      stopped = true
      window.clearTimeout(timer)
      socket?.close()
    }
  }, [cache])
}
