import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import type { BranchSubscription } from './api'

export function InvalidBranch() {
  const { t } = useTranslation()
  return (
    <AsyncContent
      state="error"
      title={t('workspace.unavailableBranch')}
      description={t('owner.chooseAnotherBranch')}
    />
  )
}

export function CoverageStatus({
  branch,
}: {
  branch: Pick<BranchSubscription, 'is_active' | 'status'>
}) {
  const { t } = useTranslation()
  return (
    <span className="inline-flex flex-wrap gap-1.5">
      <span className="rounded-full bg-muted px-2 py-0.5 text-sm">
        {t(`owner.status.${branch.status}`)}
      </span>
      {!branch.is_active && (
        <span className="rounded-full bg-muted px-2 py-0.5 text-sm">
          {t('owner.status.DISABLED')}
        </span>
      )}
    </span>
  )
}
