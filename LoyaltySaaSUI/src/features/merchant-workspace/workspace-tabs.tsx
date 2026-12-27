import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'

export function WorkspaceTabs<T extends string>({
  items,
  initial,
  label,
  tabLabel,
  children,
}: {
  items: readonly T[]
  initial: T
  label: string
  tabLabel: (tab: T) => string
  children: (tab: T) => ReactNode
}) {
  const { t } = useTranslation()
  const { search, pathname, state } = useLocation()
  const params = new URLSearchParams(search)
  const tab = items.find((item) => item === params.get('tab')) ?? initial
  return (
    <>
      <nav className="flex flex-wrap gap-1 rounded-lg bg-muted/70 p-1" aria-label={t(label)}>
        {items.map((item) => {
          const next = new URLSearchParams(params)
          next.set('tab', item)
          return (
            <Link
              key={item}
              to={{ pathname, search: next.toString() }}
              state={state}
              preventScrollReset
              aria-current={item === tab ? 'page' : undefined}
              className="rounded-md px-3 py-2.5 text-sm font-semibold hover:bg-surface/60 aria-[current=page]:bg-surface aria-[current=page]:shadow-sm"
            >
              {tabLabel(item)}
            </Link>
          )
        })}
      </nav>
      {children(tab)}
    </>
  )
}
