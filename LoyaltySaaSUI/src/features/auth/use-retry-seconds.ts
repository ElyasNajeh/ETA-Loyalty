import { useEffect, useState } from 'react'

export function useRetrySeconds(deadline?: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (deadline === undefined) return
    const timer = window.setInterval(() => {
      const time = Date.now()
      setNow(time)
      if (time >= deadline) window.clearInterval(timer)
    }, 250)
    return () => window.clearInterval(timer)
  }, [deadline])
  return deadline ? Math.max(0, Math.ceil((deadline - now) / 1000)) : 0
}
