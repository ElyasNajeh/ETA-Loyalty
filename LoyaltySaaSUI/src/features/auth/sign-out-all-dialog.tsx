import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { useSession } from './context'

type Props = Pick<ComponentProps<typeof ConfirmDialog>, 'trigger' | 'open' | 'onCancel'>

export function SignOutAllDialog(props: Props) {
  const { t } = useTranslation()
  const session = useSession()
  return (
    <ConfirmDialog
      {...props}
      title={t('auth.signOutAllQuestion')}
      description={t('auth.signOutAllDescription')}
      confirmLabel={t('auth.signOutAll')}
      onConfirm={() => void session.logout('all')}
    />
  )
}
