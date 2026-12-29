import { ChevronRight, Menu, PanelLeftClose, PanelLeftOpen } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Outlet, useLocation, useMatches, useNavigation } from 'react-router'
import { AsyncContent } from '@/components/shared/async-content'
import { Button } from '@/components/ui/button'
import { AppearanceControls } from '@/components/shared/appearance-controls'
import { useIdentity } from '@/features/auth/context'
import { workspacePaths } from '@/features/auth/contracts'
import { preferenceKey } from '@/features/preferences/preferences'
import { useDesktopLayout } from '@/hooks/use-desktop-layout'
import { AccountMenu } from './account-menu'
import { visibleNavigation, workspaceNavigation } from './navigation'
import { Sidebar } from './sidebar'
import { useWorkspaceBranding } from './branding'
import { WorkspaceBrand } from './workspace-brand'
import './workspace.css'

const Notifications = lazy(() => import('@/components/shared/notifications'))
const OwnerBranchSelector = lazy(() => import('@/features/merchant-workspace/branch-selector'))

function savedSidebar(key: string) {
  try {
    return localStorage.getItem(key) === 'collapsed'
  } catch {
    return false
  }
}

function wrapDrawerFocus(event: KeyboardEvent<HTMLDialogElement>) {
  if (event.key !== 'Tab') return
  const controls = event.currentTarget.querySelectorAll<HTMLElement>(
    'button:not(:disabled), a[href]',
  )
  const first = controls.item(0)
  const last = controls.item(controls.length - 1)
  const active = document.activeElement
  const target =
    event.shiftKey && active === first ? last : !event.shiftKey && active === last ? first : null
  if (target) {
    event.preventDefault()
    target.focus()
  }
}

export function Component() {
  const { t } = useTranslation()
  const identity = useIdentity()
  const paths = workspacePaths(identity.role)
  const branding = useWorkspaceBranding()
  const items = visibleNavigation(
    workspaceNavigation(identity.role),
    identity,
    identity.role === 'EMPLOYEE' ? true : undefined,
  )
  const key = `${preferenceKey(identity.id)}.sidebar`
  const [collapsed, setCollapsed] = useState(() => savedSidebar(key))
  const desktop = useDesktopLayout()
  const CollapseIcon = collapsed ? PanelLeftOpen : PanelLeftClose
  const collapseLabel = t(collapsed ? 'workspace.expandSidebar' : 'workspace.collapseSidebar')
  const drawer = useRef<HTMLDialogElement>(null)
  const main = useRef<HTMLElement>(null)
  const location = useLocation()
  const lastPath = useRef(location.pathname)
  const navigation = useNavigation()
  const page: unknown = useMatches().at(-1)?.handle
  const title =
    page === 'home'
      ? t(`auth.portal.${identity.role}`)
      : page === 'account'
        ? t('auth.account')
        : page === 'appearance'
          ? t('navigation.appearance')
          : page === 'merchants'
            ? t('workspace.merchants')
            : page === 'dashboard' ||
                page === 'subscriptions' ||
                page === 'payments' ||
                page === 'pricing' ||
                page === 'settings' ||
                page === 'wallet' ||
                page === 'ownerBranches' ||
                page === 'ownerCustomers' ||
                page === 'ownerTransactions' ||
                page === 'ownerLoyalty' ||
                page === 'ownerAnalytics' ||
                page === 'ownerRewards' ||
                page === 'ownerCard' ||
                page === 'ownerEmployees' ||
                page === 'ownerSubscription' ||
                page === 'marketing' ||
                page === 'quickService'
              ? t(`workspace.${page}`)
              : t('feedback.notFoundTitle')

  useEffect(() => {
    document.title = `${title} · ${t('brand.name')}`
  }, [title, t])
  useEffect(() => {
    if (drawer.current?.open) drawer.current.close()
    if (lastPath.current !== location.pathname && !location.hash) {
      main.current?.focus({ preventScroll: true })
      window.scrollTo({ top: 0 })
    }
    lastPath.current = location.pathname
  }, [location.key, location.pathname, location.hash])

  function toggleSidebar() {
    const next = !collapsed
    setCollapsed(next)
    try {
      localStorage.setItem(key, next ? 'collapsed' : 'expanded')
    } catch {
      /* Use the in-memory setting. */
    }
  }

  function closeDrawer() {
    drawer.current?.close()
  }

  return (
    <div className="workspace-shell" data-desktop={desktop} data-collapsed={desktop && collapsed}>
      <a href="#workspace-main" className="skip-link">
        {t('navigation.skip')}
      </a>
      {desktop ? (
        <Sidebar items={items} branding={branding} collapsed={collapsed} />
      ) : (
        <dialog
          ref={drawer}
          id="workspace-drawer"
          className="workspace-drawer"
          aria-label={t('workspace.navigation')}
          onKeyDown={wrapDrawerFocus}
          onClick={(event) => {
            if (event.currentTarget === event.target) closeDrawer()
          }}
        >
          <Sidebar items={items} branding={branding} close={closeDrawer} />
        </dialog>
      )}
      <div className="workspace-body">
        <header className="workspace-header" data-owner={identity.role === 'MERCHANT_OWNER'}>
          {desktop ? (
            <Button
              className="icon-button"
              variant="ghost"
              aria-label={collapseLabel}
              title={collapseLabel}
              aria-controls="workspace-sidebar"
              aria-expanded={!collapsed}
              onClick={toggleSidebar}
            >
              <CollapseIcon size={19} className="rtl:-scale-x-100" aria-hidden="true" />
            </Button>
          ) : (
            <Button
              className="icon-button"
              variant="outline"
              aria-label={t('workspace.openNavigation')}
              aria-haspopup="dialog"
              aria-controls="workspace-drawer"
              onClick={() => drawer.current?.showModal()}
            >
              <Menu size={19} aria-hidden="true" />
            </Button>
          )}
          <div className="workspace-header-context">
            <span className="workspace-header-title">{title}</span>
            {(branding.merchantName || branding.branchName) && (
              <span className="workspace-header-names">
                {branding.merchantName && <bdi>{branding.merchantName}</bdi>}
                {branding.branchName && <bdi>{branding.branchName}</bdi>}
              </span>
            )}
          </div>
          <div className="workspace-header-actions">
            <AppearanceControls />
            <AccountMenu />
          </div>
          {identity.role === 'MERCHANT_OWNER' && (
            <Suspense fallback={null}>
              <OwnerBranchSelector />
            </Suspense>
          )}
        </header>
        {!desktop && (
          <div className="workspace-mobile-brand">
            <WorkspaceBrand branding={branding} showBranch />
          </div>
        )}
        <main className="workspace-main" ref={main} tabIndex={-1} id="workspace-main">
          <AsyncContent state="success" refreshing={navigation.state === 'loading'}>
            {(page === 'home' || page === 'account' || page === 'appearance') && (
              <div className="workspace-page-header" key={page}>
                {page === 'appearance' && (
                  <nav aria-label={t('workspace.breadcrumb')} className="workspace-breadcrumb">
                    <Link to={paths.account}>{t('auth.account')}</Link>
                    <ChevronRight className="rtl:rotate-180" size={14} aria-hidden="true" />
                    <span aria-current="page">{t('navigation.appearance')}</span>
                  </nav>
                )}
                <h1>{title}</h1>
                {page === 'appearance' && <p>{t('appearance.description')}</p>}
              </div>
            )}
            <Outlet context={branding} />
          </AsyncContent>
        </main>
      </div>
      <Suspense fallback={null}>
        <Notifications />
      </Suspense>
    </div>
  )
}
