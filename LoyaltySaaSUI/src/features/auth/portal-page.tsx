import { ArrowRight } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useOutletContext } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { ApiError } from '@/lib/api/errors'
import { useIdentity } from './context'
import { workspacePaths } from './contracts'

export function Component() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const { pending, error, retry, merchantName, branchName } = useOutletContext<WorkspaceBranding>()
  return (
    <section className="account-card workspace-welcome" aria-labelledby="workspace-welcome">
      <h2 id="workspace-welcome" className="text-xl font-bold">
        <bdi>{identity.full_name}</bdi>
      </h2>
      <p className="text-sm text-muted-foreground">{t(`auth.role.${identity.role}`)}</p>
      {pending && <AsyncContent state="loading" />}
      {error && (
        <AsyncContent
          state="error"
          title={t('workspace.brandingUnavailable')}
          description={t('feedback.errorDescription')}
          error={error instanceof ApiError ? error : undefined}
          retry={retry}
        />
      )}
      {merchantName && (
        <p className="workspace-landing-context">
          <bdi>{merchantName}</bdi>
          {branchName && <bdi>{branchName}</bdi>}
        </p>
      )}
      <Button className="mt-3" asChild>
        <Link to={workspacePaths(identity.role).account}>
          {t('auth.account')}
          <ArrowRight size={17} aria-hidden="true" className="rtl:rotate-180" />
        </Link>
      </Button>
    </section>
  )
}
