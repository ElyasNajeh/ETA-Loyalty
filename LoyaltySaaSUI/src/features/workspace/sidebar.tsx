import { X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import type { NavigationItem } from './navigation'
import type { WorkspaceBranding } from './branding'
import { WorkspaceBrand } from './workspace-brand'

function NavigationLinks({
  items,
  onNavigate,
}: {
  items: readonly NavigationItem[]
  onNavigate?: () => void
}) {
  const { t } = useTranslation()
  const { pathname, search } = useLocation()
  const branch = new URLSearchParams(search).get('branch')
  return (
    <ul className="workspace-nav-list">
      {items.map(({ to, label, icon: Icon, children, descendants, related, planned }) => (
        <li key={to}>
          {planned ? (
            <span
              className="workspace-nav-link text-muted-foreground"
              title={t('workspace.planned')}
            >
              <Icon size={19} strokeWidth={1.8} aria-hidden="true" />
              <span className="workspace-nav-label">{t(label)}</span>
              <span className="sr-only"> · {t('workspace.planned')}</span>
            </span>
          ) : (
            <Link
              to={
                to.startsWith('/merchant') && branch
                  ? { pathname: to, search: new URLSearchParams({ branch }).toString() }
                  : to
              }
              aria-current={
                pathname === to ||
                (descendants && pathname.startsWith(`${to}/`)) ||
                related?.some((path) => pathname === path || pathname.startsWith(`${path}/`))
                  ? 'page'
                  : undefined
              }
              className="workspace-nav-link"
              onClick={onNavigate}
            >
              <Icon size={19} strokeWidth={1.8} aria-hidden="true" />
              <span className="workspace-nav-label">{t(label)}</span>
              <span aria-hidden="true" className="workspace-nav-tooltip">
                {t(label)}
              </span>
            </Link>
          )}
          {children?.length ? <NavigationLinks items={children} onNavigate={onNavigate} /> : null}
        </li>
      ))}
    </ul>
  )
}

export function Sidebar({
  items,
  branding,
  close,
}: {
  items: readonly NavigationItem[]
  branding: WorkspaceBranding
  close?: () => void
}) {
  const { t } = useTranslation()
  return (
    <div id={close ? undefined : 'workspace-sidebar'} className="workspace-sidebar">
      <div className="workspace-sidebar-top">
        {close && (
          <Button
            aria-label={t('workspace.closeNavigation')}
            variant="ghost"
            className="icon-button order-last"
            onClick={close}
          >
            <X size={19} aria-hidden="true" />
          </Button>
        )}
        <WorkspaceBrand branding={branding} onNavigate={close} />
      </div>
      <nav aria-label={t('workspace.navigation')} className="workspace-sidebar-nav">
        <NavigationLinks items={items} onNavigate={close} />
      </nav>
    </div>
  )
}
