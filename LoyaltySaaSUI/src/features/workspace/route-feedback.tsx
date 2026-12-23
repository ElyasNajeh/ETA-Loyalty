import { CircleAlert, FileQuestion } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { useIdentity } from '@/features/auth/context'
import { workspacePaths } from '@/features/auth/contracts'

export function WorkspaceRouteError() {
  const { t } = useTranslation()
  const { pathname, search, hash } = useLocation()
  const identity = useIdentity()
  return (
    <section
      className="account-card grid justify-items-start gap-3"
      aria-labelledby="workspace-error"
    >
      <CircleAlert aria-hidden="true" className="text-danger" />
      <h2 id="workspace-error" className="text-xl font-bold">
        {t('feedback.errorTitle')}
      </h2>
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="outline">
          <Link replace to={{ pathname, search, hash }}>
            {t('actions.retry')}
          </Link>
        </Button>
        <Button asChild variant="ghost">
          <Link to={workspacePaths(identity.role).home}>{t('auth.portalLink')}</Link>
        </Button>
      </div>
    </section>
  )
}

export function Component() {
  const { t } = useTranslation()
  const identity = useIdentity()
  return (
    <section
      className="account-card grid justify-items-start gap-3"
      aria-labelledby="workspace-not-found"
    >
      <FileQuestion aria-hidden="true" className="text-muted-foreground" />
      <h1 id="workspace-not-found" className="text-2xl font-bold">
        {t('feedback.notFoundTitle')}
      </h1>
      <p className="text-muted-foreground">{t('feedback.notFoundDescription')}</p>
      <Button asChild>
        <Link to={workspacePaths(identity.role).home}>{t('auth.portalLink')}</Link>
      </Button>
    </section>
  )
}
