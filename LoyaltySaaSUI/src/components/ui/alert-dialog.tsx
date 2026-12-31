import * as AlertDialog from '@radix-ui/react-alert-dialog'
import type { ReactElement } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from './button'

export function ConfirmDialog({
  trigger,
  title,
  description,
  confirmLabel,
  confirmDisabled = false,
  onConfirm,
  open,
  onCancel,
}: {
  trigger?: ReactElement
  open?: boolean
  onCancel?: () => void
  title: string
  description: string
  confirmLabel: string
  confirmDisabled?: boolean
  onConfirm: () => void
}) {
  const { t } = useTranslation()
  return (
    <AlertDialog.Root open={open}>
      {trigger && <AlertDialog.Trigger asChild>{trigger}</AlertDialog.Trigger>}
      <AlertDialog.Portal>
        <div aria-hidden="true" className="fixed inset-0 z-40 bg-scrim" />
        <AlertDialog.Content
          onEscapeKeyDown={onCancel}
          className="fixed start-1/2 top-1/2 z-50 grid max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-md -translate-y-1/2 -translate-x-1/2 gap-3 overflow-auto rounded-2xl border border-border bg-surface p-6 shadow-popover rtl:translate-x-1/2"
        >
          <AlertDialog.Title className="text-lg font-bold wrap-anywhere">{title}</AlertDialog.Title>
          <AlertDialog.Description className="text-sm leading-relaxed text-muted-foreground wrap-anywhere">
            {description}
          </AlertDialog.Description>
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            <AlertDialog.Cancel asChild>
              <Button variant="outline" onClick={onCancel}>
                {t('actions.cancel')}
              </Button>
            </AlertDialog.Cancel>
            <AlertDialog.Action asChild>
              <Button onClick={onConfirm} disabled={confirmDisabled}>
                {confirmLabel}
              </Button>
            </AlertDialog.Action>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  )
}
