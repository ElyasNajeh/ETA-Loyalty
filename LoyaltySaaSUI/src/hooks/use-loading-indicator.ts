import { useEffect, useRef, useState } from 'react'

const showDelay = 300
const minimumVisible = 300
const extendedDelay = 5000

export function useLoadingIndicator(pending: boolean) {
  const [visible, setVisible] = useState(false)
  const [extended, setExtended] = useState(false)
  const shownAt = useRef<number | null>(null)

  useEffect(() => {
    if (pending) {
      const show = window.setTimeout(
        () => {
          if (shownAt.current === null) shownAt.current = Date.now()
          setVisible(true)
        },
        shownAt.current === null ? showDelay : 0,
      )
      const long = window.setTimeout(() => setExtended(true), extendedDelay)
      return () => {
        window.clearTimeout(show)
        window.clearTimeout(long)
      }
    }
    const since = shownAt.current
    const hide = window.setTimeout(
      () => {
        shownAt.current = null
        setVisible(false)
      },
      since === null ? 0 : Math.max(0, since + minimumVisible - Date.now()),
    )
    const clearExtended = window.setTimeout(() => setExtended(false), 0)
    return () => {
      window.clearTimeout(hide)
      window.clearTimeout(clearExtended)
    }
  }, [pending])

  return { visible, extended: pending && extended }
}
