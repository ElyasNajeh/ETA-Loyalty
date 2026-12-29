import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import { WorkspaceTabs } from '@/features/merchant-workspace/workspace-tabs'

const tabs = ['account', 'pricing', 'appearance'] as const
const labels = {
  account: 'auth.account',
  pricing: 'workspace.pricing',
  appearance: 'navigation.appearance',
} as const

const Account = lazy(() =>
  import('@/features/auth/account-page').then(({ AccountSettings }) => ({
    default: AccountSettings,
  })),
)
const Pricing = lazy(() =>
  import('@/features/subscriptions/pricing-page').then(({ Component }) => ({ default: Component })),
)
const Appearance = lazy(() =>
  import('@/features/preferences/appearance-page').then(({ Component }) => ({
    default: Component,
  })),
)

export function Component() {
  const { t } = useTranslation()
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.settings')}</h1>
      <WorkspaceTabs
        items={tabs}
        initial="account"
        label="workspace.settings"
        tabLabel={(tab) => t(labels[tab])}
      >
        {(tab) => (
          <Suspense fallback={<AsyncContent state="loading" />}>
            {tab === 'account' ? (
              <Account embedded />
            ) : tab === 'pricing' ? (
              <Pricing />
            ) : (
              <div className="grid min-w-0 gap-3">
                <h2 className="text-lg font-semibold">{t('navigation.appearance')}</h2>
                <Appearance />
              </div>
            )}
          </Suspense>
        )}
      </WorkspaceTabs>
    </div>
  )
}
