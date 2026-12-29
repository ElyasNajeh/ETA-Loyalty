import { CircleAlert, FileQuestion } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { AsyncContent } from '@/components/shared/async-content'

export function AdminSettingsRedirect() {
  const { pathname, search, hash } = useLocation()
  const params = new URLSearchParams(search)
  const section = pathname.split('/').at(-1)
  params.set('tab', section === 'pricing' || section === 'appearance' ? section : 'account')
  return <Navigate replace to={{ pathname: '/admin/settings', search: params.toString(), hash }} />
}

export function InitialRouteLoading() {
  return (
    <main className="auth-status">
      <AsyncContent state="loading" />
    </main>
  )
}

export function RouteError() {
  const { t } = useTranslation()
  return (
    <main className="mx-auto grid min-h-[70vh] max-w-lg content-center justify-items-start gap-4 p-6">
      <CircleAlert className="size-10 text-danger" aria-hidden="true" />
      <h1 className="text-3xl font-bold">{t('feedback.errorTitle')}</h1>
      <p className="text-muted-foreground">{t('feedback.errorDescription')}</p>
      <Button onClick={() => window.location.reload()}>{t('actions.reload')}</Button>
    </main>
  )
}

export function NotFound() {
  const { t } = useTranslation()
  return (
    <main className="mx-auto grid min-h-[55vh] max-w-lg content-center justify-items-start gap-4 p-6">
      <FileQuestion className="size-10 text-muted-foreground" aria-hidden="true" />
      <h1 className="text-3xl font-bold">{t('feedback.notFoundTitle')}</h1>
      <p className="text-muted-foreground">{t('feedback.notFoundDescription')}</p>
      <Button asChild>
        <Link to="/">{t('auth.portalLink')}</Link>
      </Button>
    </main>
  )
}
