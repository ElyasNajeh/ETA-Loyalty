import { LogOut, Palette } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useOutletContext } from 'react-router'
import { Button } from '@/components/ui/button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { useIdentity, useSession } from './context'
import { workspacePaths } from './contracts'
import { PasswordForm } from './password-form'
import { ProfileForm } from './profile-form'
import { SignOutAllDialog } from './sign-out-all-dialog'

export function Component() {
  return <AccountSettings />
}

export function AccountSettings({ embedded = false }: { embedded?: boolean }) {
  const { t } = useTranslation()
  const identity = useIdentity()
  const session = useSession()
  const { merchantName, branchName } = useOutletContext<WorkspaceBranding>()
  const [profileDraft, setProfileDraft] = useState(false)
  const [passwordDraft, setPasswordDraft] = useState(false)
  return (
    <div className="grid gap-5">
      <UnsavedChanges dirty={profileDraft || passwordDraft} watchSearch={embedded} />
      <section className="account-card" aria-labelledby="account-title">
        <h2 className="text-xl font-bold" id="account-title">
          {t('workspace.accountInformation')}
        </h2>
        <ProfileForm onDraft={setProfileDraft} />
        <dl className="mt-5 grid gap-4 sm:grid-cols-2">
          {[
            ['roleLabel', t(`auth.role.${identity.role}`)],
            ['merchant', merchantName],
            ['branch', branchName],
          ]
            .filter(([, value]) => value)
            .map(([label, value]) => (
              <div key={label} className="min-w-0">
                <dt className="text-xs font-semibold text-muted-foreground">
                  {t(
                    label === 'merchant' || label === 'branch'
                      ? `workspace.${label}`
                      : `auth.${label}`,
                  )}
                </dt>
                <dd className="break-words">
                  <bdi>{value}</bdi>
                </dd>
              </div>
            ))}
        </dl>
        {!embedded && (
          <Button asChild variant="outline" className="mt-5">
            <Link to={workspacePaths(identity.role).appearance}>
              <Palette className="size-4" aria-hidden="true" />
              {t('navigation.appearance')}
            </Link>
          </Button>
        )}
      </section>
      <PasswordForm onDraft={setPasswordDraft} />
      <section className="account-card" aria-labelledby="session-title">
        <h2 className="text-xl font-bold" id="session-title">
          {t('auth.sessions')}
        </h2>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => void session.logout()}>
            <LogOut className="size-4 rtl:-scale-x-100" aria-hidden="true" />
            {t('auth.signOut')}
          </Button>
          <SignOutAllDialog trigger={<Button variant="outline">{t('auth.signOutAll')}</Button>} />
        </div>
      </section>
    </div>
  )
}
