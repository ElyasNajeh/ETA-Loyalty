import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { Toaster, toast } from 'sonner'
import { usePreferences } from '@/features/preferences/context'

export default function Notifications({ message }: { message?: string }) {
  const { t } = useTranslation()
  const { preferences } = usePreferences()
  const rtl = preferences.language === 'ar'
  useEffect(() => {
    if (message) toast.success(message, { id: 'session-notice' })
    return () => {
      toast.dismiss()
    }
  }, [message])
  return (
    <Toaster
      containerAriaLabel={t('feedback.notifications')}
      dir={rtl ? 'rtl' : 'ltr'}
      theme={preferences.theme}
      position={rtl ? 'bottom-left' : 'bottom-right'}
    />
  )
}
