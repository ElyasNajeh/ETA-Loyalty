import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { LoadingButton } from '@/components/shared/loading-button'
import { FormFailure } from '@/features/auth/form-controls'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { formatDate } from '@/lib/format'
import { useSubmissionLock } from '@/lib/forms'
import { WorkspaceDialog } from './workspace-dialog'
import { branchOperational, useBranchSubscription, useOwnerApi, type Schema } from './api'

export default function RecoveryDialog({
  customer,
  close,
}: {
  customer: Pick<Schema['CustomerResponse'], 'id' | 'full_name' | 'registration_branch_id'>
  close: () => void
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const coverage = useBranchSubscription(customer.registration_branch_id)
  const lock = useSubmissionLock()
  const [verified, setVerified] = useState(false)
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<Schema['RecoveryLink']>()
  const [error, setError] = useState<ApiError>()
  const eligible = coverage.data && branchOperational(coverage.data)
  return (
    <WorkspaceDialog title={t('owner.recover')} close={close} pending={pending}>
      <div className="grid gap-4">
        <p className="font-semibold">
          <bdi>{customer.full_name}</bdi>
        </p>
        <p>{t('owner.recoveryExplanation')}</p>
        <FormFailure error={error ?? coverage.error ?? undefined} />
        {result ? (
          <>
            <p role="status">
              {t('owner.recoveryReady', {
                date: formatDate(result.expires_at, api.language, true),
              })}
            </p>
            <Button
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(result.recovery_url)
                  toast.success(t('owner.linkCopied'))
                } catch {
                  toast.error(t('owner.copyFailed'))
                }
              }}
            >
              {t('owner.copyRecovery')}
            </Button>
          </>
        ) : eligible ? (
          <>
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-1 size-5 shrink-0"
                checked={verified}
                onChange={(event) => setVerified(event.currentTarget.checked)}
              />
              {t('owner.identityVerified')}
            </label>
            <LoadingButton
              pending={pending}
              disabled={!verified || pending}
              onClick={() =>
                void lock(async () => {
                  setPending(true)
                  setError(undefined)
                  try {
                    const link = await api.request<Schema['RecoveryLink']>(
                      `/my/customers/${customer.id}/recovery-links`,
                      {
                        method: 'POST',
                        data: { identity_verified: true },
                      },
                    )
                    setResult(link)
                  } catch (cause) {
                    const issue = normalizeApiError(cause)
                    if (issue.kind !== 'cancelled') setError(issue)
                  } finally {
                    setPending(false)
                  }
                })
              }
            >
              {t('owner.issueRecovery')}
            </LoadingButton>
          </>
        ) : (
          !coverage.isPending &&
          !coverage.error && <p role="status">{t('owner.branchOperationsUnavailable')}</p>
        )}
        <Button variant="ghost" disabled={pending} onClick={close}>
          {t('actions.close')}
        </Button>
      </div>
    </WorkspaceDialog>
  )
}
