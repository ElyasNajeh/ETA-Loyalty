import { useSyncExternalStore } from 'react'

const desktopQuery = '(min-width: 64rem)'

function subscribe(notify: () => void) {
  const media = window.matchMedia(desktopQuery)
  media.addEventListener('change', notify)
  return () => media.removeEventListener('change', notify)
}

export function useDesktopLayout() {
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(desktopQuery).matches,
    () => false,
  )
}
