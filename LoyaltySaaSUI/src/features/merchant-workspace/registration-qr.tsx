import { useQuery } from '@tanstack/react-query'
import { Copy, Download, Maximize2, Printer } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useOutletContext } from 'react-router'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { ApiError } from '@/lib/api/errors'
import { branchName, useBranchSubscription, useOwnerApi, type Schema } from './api'
import { WorkspaceDialog } from '@/components/shared/workspace-dialog'
import './registration-qr.css'

export default function RegistrationQr({
  branchId,
  close,
}: {
  branchId: string
  close: () => void
}) {
  const { t } = useTranslation()
  const { merchantName, ownerMerchant } = useOutletContext<WorkspaceBranding>()
  const api = useOwnerApi()
  const branch = useBranchSubscription(branchId)
  const [expanded, setExpanded] = useState(false)
  const query = useQuery<Schema['RegistrationLink'], ApiError>({
    queryKey: [...api.key, 'branches', 'registration-qr', branchId],
    queryFn: ({ signal }) => api.request(`/my/branches/${branchId}/registration`, { signal }),
  })

  return (
    <WorkspaceDialog
      title={t('owner.action.qr')}
      close={close}
      className={
        expanded
          ? 'registration-qr h-dvh max-h-dvh w-screen max-w-none rounded-none'
          : 'registration-qr'
      }
    >
      <QuerySection query={query}>
        {({ url, qr_code_data_uri }) => {
          const match = /^https?:\/\/[^/?#]+\/enroll\/([a-f0-9]{32})$/.exec(url)
          if (!match || !/^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(qr_code_data_uri)) {
            return <p role="alert">{t('owner.invalidRegistrationLink')}</p>
          }
          return (
            <>
              <div className="qr-print mx-auto grid max-w-lg justify-items-center gap-3 text-center">
                {ownerMerchant?.logo && (
                  <img
                    className="size-14 object-contain"
                    src={`/api/v1/public/customers/enroll/${match[1]}/logo`}
                    alt=""
                  />
                )}
                <p className="text-xl font-bold" dir="auto">
                  {merchantName}
                </p>
                {branch.data && <p dir="auto">{branchName(branch.data, api.language)}</p>}
                <img
                  className={`aspect-square w-full bg-white [image-rendering:pixelated] ${expanded ? 'max-w-sm' : 'max-w-64'}`}
                  src={qr_code_data_uri}
                  alt={t('owner.action.qr')}
                />
                <p lang="ar" dir="rtl">
                  {t('owner.scanToRegister', { lng: 'ar' })}
                </p>
                <p lang="en" dir="ltr">
                  {t('owner.scanToRegister', { lng: 'en' })}
                </p>
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(url)
                      toast.success(t('owner.linkCopied'))
                    } catch {
                      toast.error(t('owner.copyFailed'))
                    }
                  }}
                >
                  <Copy aria-hidden="true" />
                  {t('owner.copyLink')}
                </Button>
                <Button variant="outline" asChild>
                  <a download="registration-qr.png" href={qr_code_data_uri}>
                    <Download aria-hidden="true" />
                    {t('owner.downloadQr')}
                  </a>
                </Button>
                <Button variant="outline" onClick={() => window.print()}>
                  <Printer aria-hidden="true" />
                  {t('owner.printQr')}
                </Button>
                <Button
                  variant="outline"
                  aria-pressed={expanded}
                  onClick={() => setExpanded(!expanded)}
                >
                  <Maximize2 aria-hidden="true" />
                  {t('owner.expandQr')}
                </Button>
              </div>
            </>
          )
        }}
      </QuerySection>
      <Button className="mt-4" variant="ghost" onClick={close}>
        {t('actions.close')}
      </Button>
    </WorkspaceDialog>
  )
}
