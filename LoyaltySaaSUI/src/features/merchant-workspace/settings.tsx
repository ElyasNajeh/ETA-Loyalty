import { useTranslation } from 'react-i18next'
import { Link, useOutletContext } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import { MerchantEditor } from '@/features/merchants/edit-pages'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { hasCoverage, useOwnerBranch, useOwnerEntitlement } from './api'

export function Component() {
  const { t } = useTranslation()
  const branding = useOutletContext<WorkspaceBranding>()
  const entitlement = useOwnerEntitlement()
  const branch = useOwnerBranch()
  return (
    <div className="grid min-w-0 gap-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-bold">{t('owner.profile')}</h1>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline">
            <Link to={branch.link('/merchant/account')}>{t('auth.account')}</Link>
          </Button>
          <Button asChild variant="outline">
            <Link to={branch.link('/merchant/account/appearance')}>
              {t('navigation.appearance')}
            </Link>
          </Button>
        </div>
      </header>
      {entitlement.data && !hasCoverage(entitlement.data.status) && (
        <p role="status">{t('owner.readOnly')}</p>
      )}
      {entitlement.error && (
        <AsyncContent
          state="error"
          title={t('feedback.errorTitle')}
          description={t('feedback.errorDescription')}
          error={entitlement.error}
          retry={() => void entitlement.refetch()}
        />
      )}
      {branding.ownerMerchant ? (
        <MerchantEditor
          key={branding.ownerMerchant.id}
          merchant={branding.ownerMerchant}
          owner
          readOnly={!hasCoverage(entitlement.data?.status)}
          returnTo={`/merchant${branch.selected ? `?${new URLSearchParams({ branch: branch.selected })}` : ''}`}
        />
      ) : branding.error ? (
        <AsyncContent
          state="error"
          title={t('workspace.brandingUnavailable')}
          description={t('feedback.errorDescription')}
          retry={branding.retry}
        />
      ) : (
        <AsyncContent state="loading" />
      )}
    </div>
  )
}
