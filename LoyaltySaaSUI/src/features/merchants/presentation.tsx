import { Building2 } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { toast } from 'sonner'
import { LoadingButton } from '@/components/shared/loading-button'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { FormFailure } from '@/features/auth/form-controls'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { apiResourceUrl } from '@/lib/api/config'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { useSubmissionLock } from '@/lib/forms'
import { merchantApi, type Merchant } from './api'

export function PageHeader({
  title,
  description,
  back,
  action,
}: {
  title: string
  description?: string
  back?: { to: string; label: string }
  action?: ReactNode
}) {
  const { t } = useTranslation()
  return (
    <div className="workspace-page-header flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        {back && (
          <nav aria-label={t('workspace.breadcrumb')} className="workspace-breadcrumb">
            <Link to={back.to}>{back.label}</Link>
          </nav>
        )}
        <h1 className="wrap-anywhere">{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {action}
    </div>
  )
}

export function StatusBadge({ active }: { active: boolean }) {
  const { t } = useTranslation()
  return (
    <span
      className={
        active
          ? 'inline-flex items-center gap-1.5 rounded-full bg-success/10 px-2.5 py-1 text-xs font-semibold text-success'
          : 'inline-flex items-center gap-1.5 rounded-full bg-muted px-2.5 py-1 text-xs font-semibold text-muted-foreground'
      }
    >
      <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />
      {t(active ? 'manage.active' : 'manage.inactive')}
    </span>
  )
}

export function StatusAction({
  active,
  scope,
  onChange,
}: {
  active: boolean
  scope: 'merchant' | 'branch' | 'owner'
  onChange: (active: boolean) => Promise<void>
}) {
  const { t } = useTranslation()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError>()
  const wait = useRetrySeconds(error?.info.retryAt)
  const lock = useSubmissionLock()
  const action = active ? 'deactivate' : 'activate'
  async function apply() {
    await lock(async () => {
      setPending(true)
      setError(undefined)
      try {
        await onChange(!active)
        toast.success(t('manage.statusSaved'))
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') setError(issue)
      } finally {
        setPending(false)
      }
    })
  }
  return (
    <div className="min-w-0">
      <ConfirmDialog
        trigger={
          <LoadingButton
            variant="ghost"
            className="px-2 text-xs"
            pending={pending}
            disabled={wait > 0}
          >
            {t(`manage.${action}`)}
          </LoadingButton>
        }
        title={t(`manage.status.${scope}.${action}.title`)}
        description={t(`manage.status.${scope}.${action}.description`)}
        confirmLabel={t(`manage.${action}`)}
        onConfirm={() => void apply()}
      />
      <FormFailure error={error} wait={wait} />
    </div>
  )
}

export function MerchantLogo({ merchant, name }: { merchant: Merchant; name: string }) {
  const [failed, setFailed] = useState<string | null>(null)
  const reference = merchant.logo
  return (
    <span className="grid size-11 shrink-0 place-items-center overflow-hidden rounded-full bg-muted p-1 text-muted-foreground">
      {reference && failed !== reference ? (
        <img
          className="size-full object-contain"
          width={36}
          height={36}
          loading="lazy"
          src={`${apiResourceUrl(`${merchantApi(merchant.id)}/logo`)}?v=${encodeURIComponent(merchant.updated_at)}`}
          alt={name}
          onError={() => setFailed(reference)}
        />
      ) : (
        <Building2 className="size-5" aria-hidden="true" />
      )}
    </span>
  )
}
