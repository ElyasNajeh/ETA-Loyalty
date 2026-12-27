import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useLocation, useOutletContext } from 'react-router'
import { useIdentity } from '@/features/auth/context'
import { AsyncContent } from '@/components/shared/async-content'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { hasCoverage, useOwnerBranch, useOwnerEntitlement } from './api'

import { WorkspaceTabs } from './workspace-tabs'

const Account = lazy(() =>
  import('@/features/auth/account-page').then(({ AccountSettings }) => ({
    default: AccountSettings,
  })),
)
const Appearance = lazy(() =>
  import('@/features/preferences/appearance-page').then(({ Component }) => ({
    default: Component,
  })),
)
const MerchantEditor = lazy(() =>
  import('@/features/merchants/edit-pages').then(({ MerchantEditor }) => ({
    default: MerchantEditor,
  })),
)
const tabs = ['account', 'merchant', 'appearance'] as const
const employeeTabs = ['account', 'appearance'] as const

export function Component() {
  const { t } = useTranslation()
  const { role } = useIdentity()
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.settings')}</h1>
      <WorkspaceTabs
        items={role === 'EMPLOYEE' ? employeeTabs : tabs}
        initial="account"
        label="workspace.settings"
        tabLabel={(tab) => t(`owner.settingsTab.${tab}`)}
      >
        {(tab) => (
          <Suspense fallback={<AsyncContent state="loading" />}>
            {tab === 'account' ? (
              <Account embedded />
            ) : tab === 'appearance' ? (
              <div className="grid gap-3">
                <h2 className="text-lg font-semibold">{t('owner.settingsTab.appearance')}</h2>
                <Appearance />
              </div>
            ) : (
              <MerchantSettings />
            )}
          </Suspense>
        )}
      </WorkspaceTabs>
    </div>
  )
}

export function SettingsRedirect() {
  const { role } = useIdentity()
  const { pathname, search, hash } = useLocation()
  const params = new URLSearchParams(search)
  params.set('tab', pathname.endsWith('/appearance') ? 'appearance' : 'account')
  return (
    <Navigate
      replace
      to={{
        pathname: role === 'EMPLOYEE' ? '/employee/settings' : '/merchant/settings',
        search: params.toString(),
        hash,
      }}
    />
  )
}

function MerchantSettings() {
  const { t } = useTranslation()
  const branding = useOutletContext<WorkspaceBranding>()
  const entitlement = useOwnerEntitlement()
  const branch = useOwnerBranch()
  return (
    <div className="grid min-w-0 gap-4">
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
