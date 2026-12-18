import { useCallback, useEffect, useState } from 'react'
import type { Session } from './types'
import { mockRequest } from './mock'

export const USE_MOCK = (import.meta.env.VITE_USE_MOCK ?? '1') !== '0'

export class ApiError extends Error {
  code: string
  constructor(code: string, message: string) {
    super(message)
    this.code = code
  }
}

const KEY = 'gait-session'
// 탭마다 다른 역할로 열 수 있게 sessionStorage를 쓴다.
export const session = {
  get(): Session | null {
    const raw = sessionStorage.getItem(KEY)
    return raw ? (JSON.parse(raw) as Session) : null
  },
  set(value: Session | null) {
    if (value) sessionStorage.setItem(KEY, JSON.stringify(value))
    else sessionStorage.removeItem(KEY)
  },
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (USE_MOCK) return mockRequest(method, path, body, session.get()) as Promise<T>
  const token = session.get()?.token
  const res = await fetch(`/api/v1${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) throw new ApiError(data?.error?.code ?? 'UPSTREAM', data?.error?.message ?? '서버에 연결하지 못했습니다.')
  return data as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T>(path: string, body: unknown = {}) => request<T>('POST', path, body),
  patch: <T>(path: string, body: unknown) => request<T>('PATCH', path, body),
}

/** path를 읽고, pollMs가 있으면 그 간격으로 다시 읽는다. */
export function useApi<T>(path: string | null, pollMs = 0) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null })
  const [tick, setTick] = useState(0)
  const reload = useCallback(() => setTick((t) => t + 1), [])
  useEffect(() => {
    if (!path) return
    let alive = true
    const load = () =>
      api.get<T>(path).then(
        (data) => alive && setState({ path, data }),
        (e: Error) => alive && setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: e.message })),
      )
    load()
    const timer = pollMs ? setInterval(load, pollMs) : undefined
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [path, pollMs, tick])
  const current = state.path === path
  return { data: current ? state.data : undefined, error: current ? state.error : undefined, reload }
}
