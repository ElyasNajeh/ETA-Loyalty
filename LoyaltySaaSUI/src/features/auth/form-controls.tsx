import { CircleAlert, Eye, EyeOff } from 'lucide-react'
import { useState, type ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import type { ApiError } from '@/lib/api/errors'

export function PasswordInput({ id, ...props }: Omit<ComponentProps<'input'>, 'type'>) {
  const { t } = useTranslation()
  const [visible, setVisible] = useState(false)
  const Icon = visible ? EyeOff : Eye
  return (
    <div className="password-control">
      <input
        {...props}
        id={id}
        className="auth-input"
        type={visible ? 'text' : 'password'}
        dir="ltr"
        spellCheck={false}
        autoCapitalize="none"
      />
      <button
        type="button"
        title={t(visible ? 'auth.hidePassword' : 'auth.showPassword')}
        aria-label={t(visible ? 'auth.hidePassword' : 'auth.showPassword')}
        aria-controls={id}
        onClick={() => setVisible(!visible)}
      >
        <Icon className="size-5" aria-hidden="true" />
      </button>
    </div>
  )
}

export function FormFailure({ error, wait = 0 }: { error?: ApiError; wait?: number }) {
  const { t } = useTranslation()
  if (!error) return null
  return (
    <div className="auth-error" role="alert">
      <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div>
        <p>{t(error.messageKey)}</p>
        {wait > 0 && <p>{t('feedback.retry', { count: wait })}</p>}
      </div>
    </div>
  )
}
