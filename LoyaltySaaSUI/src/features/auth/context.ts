import { createContext, useContext, useSyncExternalStore } from 'react'
import type { createSession } from './session'

type Session = ReturnType<typeof createSession>
export const AuthContext = createContext<Session | null>(null)

export function useSession() {
  const session = useContext(AuthContext)
  if (!session) throw new Error('AuthProvider is required')
  return session
}

export function useAuth() {
  const session = useSession()
  return useSyncExternalStore(session.subscribe, session.snapshot)
}

export function useIdentity() {
  const state = useAuth()
  if (state.status !== 'authenticated') throw new Error('Verified identity is required')
  return state.identity
}
