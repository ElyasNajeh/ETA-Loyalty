import { useEffect, useState, type ReactNode } from 'react'
import { AuthContext } from './context'
import { listenForSessionChanges } from './coordination'
import { createSession } from './session'

export function AuthProvider({
  children,
  session: supplied,
}: {
  children: ReactNode
  session?: ReturnType<typeof createSession>
}) {
  const [session] = useState(() => supplied ?? createSession())
  useEffect(() => {
    function reviewVisibility() {
      if (document.visibilityState === 'visible') void session.recheck(true)
    }
    const stopListening = listenForSessionChanges((change) => void session.receive(change))
    document.addEventListener('visibilitychange', reviewVisibility)
    void session.restore()
    return () => {
      stopListening()
      document.removeEventListener('visibilitychange', reviewVisibility)
    }
  }, [session])
  return <AuthContext.Provider value={session}>{children}</AuthContext.Provider>
}
