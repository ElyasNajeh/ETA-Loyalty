import { lazy, Suspense } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import { useOwnerBranch } from './api'
import { InvalidBranch } from './presentation'
import { WorkspaceTabs } from './workspace-tabs'

const Design = lazy(() => import('./card-design'))
const Records = lazy(() => import('./wallet-records'))
const Proximity = lazy(() => import('./card-proximity'))
const tabs = ['design', 'proximity', 'apple', 'google'] as const

export function Component() {
  const { t } = useTranslation()
  const branch = useOwnerBranch()
  if (branch.invalid) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <h1 className="text-2xl font-bold">{t('workspace.ownerCard')}</h1>
      <WorkspaceTabs
        items={tabs}
        initial="design"
        label="workspace.ownerCard"
        tabLabel={(tab) => t(`owner.cardTab.${tab}`)}
      >
        {(tab) => (
          <Suspense fallback={<AsyncContent state="loading" />}>
            {tab === 'design' ? (
              branch.branchId ? (
                <Design key={branch.branchId} branchId={branch.branchId} />
              ) : (
                <p className="workspace-panel text-sm">{t('owner.cardChooseBranch')}</p>
              )
            ) : tab === 'proximity' ? (
              branch.branchId ? (
                <Proximity key={branch.branchId} branchId={branch.branchId} />
              ) : (
                <p className="workspace-panel text-sm">{t('owner.cardChooseBranch')}</p>
              )
            ) : (
              <Records
                key={`${tab}:${branch.selected}`}
                provider={tab === 'apple' ? 'APPLE' : 'GOOGLE'}
                branchId={branch.branchId}
              />
            )}
          </Suspense>
        )}
      </WorkspaceTabs>
    </div>
  )
}
