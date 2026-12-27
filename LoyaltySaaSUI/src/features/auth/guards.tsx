import { ShieldAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, Outlet, useLocation, useOutletContext } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import { AppearanceControls } from '@/components/shared/appearance-controls'
import { useAuth, useSession } from './context'
import { canAccess, portals, safeDestination } from './contracts'

export function SessionGate() {
  const { t } = useTranslation()
  const state = useAuth()
  const session = useSession()
  if (state.status === 'checking' || state.status === 'signing-out') {
    return (
      <main className="auth-status">
        <AsyncContent state="loading" />
      </main>
    )
  }
  if (state.status === 'restricted' || state.status === 'unavailable') {
    return (
      <main className="auth-status">
        <AppearanceControls />
        <h1 className="text-2xl font-bold">
          {t(state.status === 'restricted' ? 'auth.accessRestricted' : 'auth.sessionUnavailable')}
        </h1>
        <AsyncContent
          state="error"
          title={t('auth.sessions')}
          description=""
          error={state.error}
          retry={() => {
            void (state.logout ? session.logout(state.logout) : session.restore())
          }}
        />
        {!state.logout && (
          <Button variant="outline" onClick={() => void session.logout()}>
            {t('auth.signOut')}
          </Button>
        )}
      </main>
    )
  }
  return <Outlet />
}

export function PortalEntry() {
  const state = useAuth()
  if (state.status === 'authenticated')
    return <Navigate to={portals[state.identity.role]} replace />
  return <Navigate to="/login" replace />
}

export function GuestOnly() {
  const state = useAuth()
  const { state: locationState } = useLocation()
  if (state.status !== 'authenticated') return <Outlet />
  const destination: unknown =
    locationState && typeof locationState === 'object' && 'returnTo' in locationState
      ? locationState.returnTo
      : undefined
  return <Navigate to={safeDestination(destination, state.identity.role)} replace />
}

export function RequireAccess(rule: Parameters<typeof canAccess>[1]) {
  const state = useAuth()
  const { pathname } = useLocation()
  const context = useOutletContext()
  if (state.status !== 'authenticated')
    return <Navigate to="/login" replace state={{ returnTo: pathname }} />
  return canAccess(state.identity, rule) ? (
    <Outlet context={context} />
  ) : (
    <AccessDenied home={portals[state.identity.role]} />
  )
}

function AccessDenied({ home }: { home: string }) {
  const { t } = useTranslation()
  return (
    <main className="auth-status">
      <ShieldAlert className="size-9 text-muted-foreground" aria-hidden="true" />
      <h1 className="text-2xl font-bold">{t('auth.accessDenied')}</h1>
      <p className="text-muted-foreground">{t('api.forbidden')}</p>
      <Button asChild>
        <Link to={home}>{t('auth.portalLink')}</Link>
      </Button>
    </main>
  )
}
