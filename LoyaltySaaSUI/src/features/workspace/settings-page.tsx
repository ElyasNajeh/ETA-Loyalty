import { CreditCard, Palette, UserRound } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'

export function Component() {
  const { t } = useTranslation()
  const items = [
    ['/admin/account', 'auth.account', UserRound],
    ['/admin/settings/pricing', 'workspace.pricing', CreditCard],
    ['/admin/settings/appearance', 'navigation.appearance', Palette],
  ] as const
  return (
    <nav aria-label={t('workspace.settings')} className="grid gap-3 sm:grid-cols-3">
      {items.map(([path, label, Icon]) => (
        <Link
          key={path}
          to={path}
          className="account-card flex items-center gap-3 font-semibold hover:bg-muted"
        >
          <Icon className="size-5" aria-hidden="true" />
          {t(label)}
        </Link>
      ))}
    </nav>
  )
}
