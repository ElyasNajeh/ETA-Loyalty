import { LoaderCircle } from 'lucide-react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { useLoadingIndicator } from '@/hooks/use-loading-indicator'

export function LoadingButton({
  pending,
  disabled,
  children,
  ...props
}: ComponentProps<typeof Button> & { pending: boolean }) {
  const { t } = useTranslation()
  const { visible, extended } = useLoadingIndicator(pending)
  return (
    <>
      <Button {...props} disabled={disabled || pending} aria-busy={pending}>
        {visible && <LoaderCircle className="size-4 motion-safe:animate-spin" aria-hidden="true" />}
        {children}
      </Button>
      {extended && (
        <p role="status" className="mt-2 text-sm text-muted-foreground">
          {t('feedback.extended')}
        </p>
      )}
    </>
  )
}
