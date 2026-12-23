import { Building2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { EmployeeMerchantMark, OwnerMerchantMark } from '@/components/shared/brand-mark'
import { EtaMark } from '@/components/shared/eta-mark'
import { useIdentity } from '@/features/auth/context'
import { workspacePaths } from '@/features/auth/contracts'
import type { WorkspaceBranding } from './branding'

export function WorkspaceBrand({
  branding,
  onNavigate,
  showBranch,
}: {
  branding: WorkspaceBranding
  onNavigate?: () => void
  showBranch?: boolean
}) {
  const { t } = useTranslation()
  const { role } = useIdentity()
  const { merchantName, ownerMerchant } = branding
  return (
    <Link
      to={workspacePaths(role).home}
      className="workspace-brand"
      title={t('workspace.home')}
      onClick={onNavigate}
    >
      <span className="workspace-mark">
        {role === 'SUPER_ADMIN' ? (
          <EtaMark />
        ) : role === 'EMPLOYEE' ? (
          <EmployeeMerchantMark />
        ) : ownerMerchant ? (
          <OwnerMerchantMark merchant={ownerMerchant} />
        ) : (
          <Building2 size={22} aria-hidden="true" />
        )}
      </span>
      <span className="workspace-brand-text">
        <bdi>{merchantName ?? t(role === 'SUPER_ADMIN' ? 'brand.name' : 'workspace.merchant')}</bdi>
        <span>
          {showBranch && branding.branchName ? (
            <bdi>{branding.branchName}</bdi>
          ) : (
            t(`auth.role.${role}`)
          )}
        </span>
      </span>
    </Link>
  )
}
