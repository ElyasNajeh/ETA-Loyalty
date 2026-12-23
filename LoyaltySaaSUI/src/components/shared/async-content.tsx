import { CircleAlert, Inbox, LoaderCircle } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { useLoadingIndicator } from '@/hooks/use-loading-indicator'
import type { ApiError } from '@/lib/api/errors'

type Content =
  | { state: 'loading' }
  | { state: 'success'; children: ReactNode; refreshing?: boolean }
  | { state: 'empty'; title: string; description: string; filtered?: boolean }
  | { state: 'error'; title: string; description: string; error?: ApiError; retry?: () => void }

export function AsyncContent(content: Content) {
  const { t } = useTranslation()
  const pending =
    content.state === 'loading' || (content.state === 'success' && Boolean(content.refreshing))
  const { visible, extended } = useLoadingIndicator(pending)
  return (
    <div aria-busy={pending} className="relative min-w-0">
      {content.state === 'success' && content.children}
      {content.state === 'loading' && visible && (
        <div className="grid min-h-36 content-center gap-3 p-4" role="status">
          <span className="sr-only">{t('feedback.loading')}</span>
          <span className="h-4 w-2/5 rounded bg-muted" />
          <span className="h-3 w-4/5 rounded bg-muted" />
          <span className="h-3 w-3/5 rounded bg-muted" />
        </div>
      )}
      {content.state === 'empty' && (
        <StateMessage
          icon={Inbox}
          title={content.filtered ? t('feedback.noMatches') : content.title}
          description={content.filtered ? t('feedback.noMatchesDescription') : content.description}
        />
      )}
      {content.state === 'error' && (
        <StateMessage
          icon={CircleAlert}
          title={content.title}
          description={content.error ? t(content.error.messageKey) : content.description}
        >
          {content.retry && (
            <Retry onRetry={content.retry} deadline={content.error?.info.retryAt} />
          )}
        </StateMessage>
      )}
      {visible && content.state !== 'loading' && (
        <span className="absolute end-1 top-1" role="status">
          <LoaderCircle
            className="size-4 text-muted-foreground motion-safe:animate-spin"
            aria-hidden="true"
          />
          <span className="sr-only">{t('feedback.loading')}</span>
        </span>
      )}
      {extended && (
        <p role="status" className="pt-2 text-sm text-muted-foreground">
          {t('feedback.extended')}
        </p>
      )}
    </div>
  )
}

function StateMessage({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon: typeof Inbox
  title: string
  description: string
  children?: ReactNode
}) {
  return (
    <div className="grid min-h-37 justify-items-center gap-2 px-2 py-5 text-center">
      <Icon className="size-7 text-muted-foreground" aria-hidden="true" />
      <p className="font-semibold">{title}</p>
      <p className="text-sm text-muted-foreground">{description}</p>
      {children}
    </div>
  )
}

function Retry({ deadline, onRetry }: { deadline?: number; onRetry: () => void }) {
  const { t } = useTranslation()
  const [now, setNow] = useState(() => Date.now())
  const wait = Math.max(0, Math.ceil(((deadline ?? now) - now) / 1000))
  useEffect(() => {
    if (!wait) return
    const timer = window.setTimeout(() => setNow(Date.now()), 1000)
    return () => window.clearTimeout(timer)
  }, [now, wait])
  return (
    <Button variant="outline" onClick={onRetry} disabled={wait > 0} className="mt-1">
      {wait > 0 ? t('feedback.retry', { count: wait }) : t('actions.retry')}
    </Button>
  )
}
