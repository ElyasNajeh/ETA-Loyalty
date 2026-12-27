import { ChevronDown, KeyRound, LogOut, Palette, ShieldCheck, UserRound } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { useIdentity, useSession } from '@/features/auth/context'
import { workspacePaths } from '@/features/auth/contracts'
import { SignOutAllDialog } from '@/features/auth/sign-out-all-dialog'

export function AccountMenu() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const session = useSession()
  const paths = workspacePaths(identity.role)
  const id = useId()
  const popover = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const [confirm, setConfirm] = useState(false)
  const location = useLocation()
  const owner = identity.role === 'MERCHANT_OWNER'
  function settingsTab(tab: string, hash = '') {
    const params = new URLSearchParams({ tab })
    const branch = new URLSearchParams(location.search).get('branch')
    if (branch) params.set('branch', branch)
    return { pathname: '/merchant/settings', search: params.toString(), hash }
  }
  useEffect(() => {
    popover.current?.hidePopover?.()
  }, [location.key])

  function close() {
    popover.current?.hidePopover?.()
  }

  return (
    <div className="workspace-account">
      <Button
        aria-label={t('workspace.accountMenuFor', { name: identity.full_name })}
        ref={trigger}
        popoverTarget={id}
        variant="ghost"
        className="workspace-account-trigger"
      >
        <span className="workspace-avatar" aria-hidden="true">
          <UserRound size={18} />
        </span>
        <bdi className="workspace-account-name">{identity.full_name}</bdi>
        <ChevronDown className="workspace-account-chevron" size={16} aria-hidden="true" />
      </Button>
      <div
        ref={popover}
        id={id}
        popover="auto"
        role="group"
        className="workspace-popover"
        aria-label={t('workspace.accountMenu')}
      >
        <div className="workspace-popover-identity">
          <bdi className="block font-bold">{identity.full_name}</bdi>
          <span className="text-xs text-muted-foreground">{t(`auth.role.${identity.role}`)}</span>
        </div>
        <Link
          className="workspace-popover-action"
          to={owner ? settingsTab('account') : paths.account}
          onClick={close}
        >
          <UserRound size={17} aria-hidden="true" />
          {t('auth.account')}
        </Link>
        <Link
          className="workspace-popover-action"
          to={owner ? settingsTab('appearance') : paths.appearance}
          onClick={close}
        >
          <Palette size={17} aria-hidden="true" />
          {t('navigation.appearance')}
        </Link>
        <Link
          className="workspace-popover-action"
          to={
            owner ? settingsTab('account', '#change-password') : `${paths.account}#change-password`
          }
          onClick={close}
        >
          <KeyRound size={17} aria-hidden="true" />
          {t('auth.changePassword')}
        </Link>
        <div className="workspace-popover-session">
          <button
            type="button"
            className="workspace-popover-action"
            onClick={() => {
              close()
              void session.logout()
            }}
          >
            <LogOut className="rtl:-scale-x-100" size={17} aria-hidden="true" />
            {t('auth.signOut')}
          </button>
          <button
            type="button"
            className="workspace-popover-action"
            onClick={() => {
              close()
              setConfirm(true)
            }}
          >
            <ShieldCheck size={17} aria-hidden="true" />
            {t('auth.signOutAll')}
          </button>
        </div>
      </div>
      <SignOutAllDialog
        open={confirm}
        onCancel={() => {
          setConfirm(false)
          requestAnimationFrame(() => trigger.current?.focus())
        }}
      />
    </div>
  )
}
