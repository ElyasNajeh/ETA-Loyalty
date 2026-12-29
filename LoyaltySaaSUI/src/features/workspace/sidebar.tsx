import { ChevronDown, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import type { NavigationItem } from './navigation'
import type { WorkspaceBranding } from './branding'
import { WorkspaceBrand } from './workspace-brand'

const groups = [
  { label: 'workspace.groupOverview', items: ['home', 'dashboard', 'ownerAnalytics'] },
  {
    label: 'workspace.groupManagement',
    items: ['merchants', 'ownerBranches', 'ownerEmployees', 'ownerCustomers'],
  },
  {
    label: 'workspace.groupLoyalty',
    items: ['quickService', 'ownerLoyalty', 'ownerRewards', 'ownerCard', 'ownerTransactions'],
  },
  { label: 'workspace.groupEngagement', items: ['wallet', 'marketing'] },
  {
    label: 'workspace.groupAdministration',
    items: ['subscriptions', 'payments', 'ownerSubscription', 'settings'],
  },
] as const

function matchesPage(pathname: string, { to, descendants, related }: NavigationItem) {
  return (
    pathname === to ||
    (descendants && pathname.startsWith(`${to}/`)) ||
    related?.some((path) => pathname === path || pathname.startsWith(`${path}/`))
  )
}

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
      {items.map((item) => {
        const { to, label, icon: Icon, children, planned } = item
        return (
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
                aria-current={matchesPage(pathname, item) ? 'page' : undefined}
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
        )
      })}
    </ul>
  )
}

export function Sidebar({
  items,
  branding,
  close,
  collapsed = false,
}: {
  items: readonly NavigationItem[]
  branding: WorkspaceBranding
  close?: () => void
  collapsed?: boolean
}) {
  const { t } = useTranslation()
  const { pathname } = useLocation()
  const [hiddenGroups, setHiddenGroups] = useState<Record<string, string | undefined>>({})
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
        {groups.map((group) => {
          const links = items.filter(({ label }) =>
            group.items.some((item) => label === `workspace.${item}`),
          )
          if (!links.length) return null
          const active = links.some((item) => matchesPage(pathname, item))
          const hiddenOn = hiddenGroups[group.label]
          const expanded = collapsed || !hiddenOn || (active && hiddenOn !== pathname)
          return (
            <div key={group.label} className="workspace-nav-group">
              {!collapsed && (
                <button
                  type="button"
                  aria-expanded={expanded}
                  className="workspace-nav-group-toggle"
                  onClick={() =>
                    setHiddenGroups((previous) => ({
                      ...previous,
                      [group.label]: expanded ? pathname : undefined,
                    }))
                  }
                >
                  {t(group.label)}
                  <ChevronDown
                    aria-hidden="true"
                    className={`size-4 transition-transform motion-reduce:transition-none ${expanded ? '' : '-rotate-90 rtl:rotate-90'}`}
                  />
                </button>
              )}
              {expanded && <NavigationLinks items={links} onNavigate={close} />}
            </div>
          )
        })}
      </nav>
    </div>
  )
}
