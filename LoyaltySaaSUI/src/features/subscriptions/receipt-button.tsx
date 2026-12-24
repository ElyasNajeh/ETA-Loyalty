import { Download } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { toast } from 'sonner'
import { LoadingButton } from '@/components/shared/loading-button'
import { useRetrySeconds } from '@/features/auth/use-retry-seconds'
import { normalizeApiError } from '@/lib/api/errors'
import { useSubmissionLock } from '@/lib/forms'
import { base, useBillingApi } from './api'

export function ReceiptButton({ payment, batch = false }: { payment: string; batch?: boolean }) {
  const { t } = useTranslation()
  const api = useBillingApi()
  const lock = useSubmissionLock()
  const [busy, setBusy] = useState(false)
  const [retryAt, setRetryAt] = useState<number>()
  const wait = useRetrySeconds(retryAt)
  async function download() {
    if (wait > 0) return
    await lock(async () => {
      setBusy(true)
      try {
        const blob = await api.request<Blob>(
          `${base}/${batch ? 'batches' : 'payments'}/${payment}/receipt`,
          {
            responseType: 'blob',
          },
        )
        if (blob.type !== 'application/pdf' || blob.size === 0) throw Error('Invalid receipt')
        const url = URL.createObjectURL(blob)
        const link = document.createElement('a')
        link.href = url
        link.download = `ETA-${payment}.pdf`
        link.click()
        window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      } catch (failure) {
        const issue = normalizeApiError(failure)
        if (issue.kind !== 'cancelled') {
          setRetryAt(issue.info.retryAt)
          toast.error(t(issue.info.status === 429 ? 'api.rateLimit' : 'billing.receiptFailed'))
        }
      } finally {
        setBusy(false)
      }
    })
  }
  return (
    <LoadingButton
      variant="outline"
      pending={busy}
      disabled={wait > 0}
      onClick={() => void download()}
    >
      <Download className="size-4" aria-hidden="true" />
      {t(batch ? 'billing.batchReceipt' : 'billing.receipt')}
    </LoadingButton>
  )
}
