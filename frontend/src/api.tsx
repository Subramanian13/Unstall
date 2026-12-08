import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import createClient from 'openapi-fetch'
import type { components, paths } from './schema'

export type Schema = components['schemas']
export type Actor = Schema['ConsoleSession']
export type Client = ReturnType<typeof createClient<paths>>
export function client(token = '') {
  return createClient<paths>({ baseUrl: new URL('/api', window.location.origin).toString(), headers: token ? { Authorization: 'Bearer ' + token } : {} })
}

const errors: Record<number, string> = {
  401: 'Your credential is invalid or no longer active. Reconnect to continue.',
  403: 'This credential does not have permission for that action.',
  404: 'That record is unavailable in this workspace.',
  409: 'The record changed or is ineligible. Review its current state and try again.',
  502: 'The backend is temporarily unavailable. Try refreshing.',
  503: 'The backend is temporarily unavailable. Try refreshing.',
}
export class ApiError extends Error {
  constructor(public status: number, public detail?: unknown) { super(errors[status] ?? 'The request could not be completed.') }
}
export async function read<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let result: Awaited<typeof request>
  try { result = await request } catch { throw new ApiError(503) }
  if (!result.response.ok) throw new ApiError(result.response.status, result.error)
  return result.data as T
}
export function message(error: unknown) { return error instanceof Error ? error.message : 'Try again in a moment.' }
export function workspaceKey(actor: Actor, ...path: string[]) { return [actor.agency_slug, actor.actor, ...path] }
type Session = { actor: Actor; api: Client; logout: () => void; path: { agency_slug: string } }
const Context = createContext<Session | null>(null)
export function useSession() {
  const value = useContext(Context)
  if (!value) throw new Error('A workspace session is required')
  return value
}
export function SessionRoot({ children, login }: {
  children: ReactNode; login: (connect: (token: string) => Promise<void>) => ReactNode
}) {
  const [current, setCurrent] = useState<{actor: Actor; api: Client} | null>(null)
  const [epoch, setEpoch] = useState(0)
  const cache = useMemo(() => new QueryClient({ defaultOptions: { queries: { staleTime: 25_000, retry: false, refetchOnWindowFocus: false } } }), [epoch])
  async function connect(token: string) {
    const api = client(token.trim())
    const actor = await read(api.GET('/session'))
    await cache.cancelQueries()
    cache.clear()
    setEpoch(value => value + 1)
    setCurrent({actor, api})
  }
  if (!current) return login(connect)
  return <QueryClientProvider client={cache}><Context.Provider value={{ ...current,
    path: { agency_slug: current.actor.agency_slug }, logout: () => { cache.clear(); setEpoch(epoch + 1); setCurrent(null) },
  }}>{children}</Context.Provider></QueryClientProvider>
}
export function useDirectory() {
  const { actor, api, path } = useSession()
  return useQuery({ queryKey: workspaceKey(actor, 'directory'),
    queryFn: () => read(api.GET('/agencies/{agency_slug}/directory', { params: { path, query: { limit: 50 } } })) })
}
