import { useEffect, useId, useRef, type ReactNode } from 'react'
import { cn } from '@/lib/cn'

export function WorkspaceDialog({
  title,
  close,
  pending,
  className = '',
  children,
}: {
  title: string
  close: () => void
  pending?: boolean
  className?: string
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    const trigger = document.activeElement
    dialog?.showModal()
    return () => {
      dialog?.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus()
    }
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault()
        if (!pending) close()
      }}
      className={cn(
        'fixed inset-0 m-auto max-h-[calc(100dvh-1rem)] w-[calc(100%-1rem)] max-w-lg overflow-auto rounded-xl border border-border bg-surface p-4 text-foreground shadow-lg backdrop:bg-scrim sm:p-6',
        className,
      )}
    >
      <h2 id={id} className="mb-4 text-xl font-bold">
        {title}
      </h2>
      {children}
    </dialog>
  )
}
