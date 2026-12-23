// Apply device preferences before the first paint. Account preferences load after identity is known.
;(function () {
  let saved
  try {
    saved = JSON.parse(localStorage.getItem('loyaltysaas.preferences.v1.device') || 'null')
  } catch {
    // Storage can be unavailable or hold invalid data.
  }
  const language = saved?.language === 'en' ? 'en' : 'ar'
  const systemDark = window.matchMedia('(prefers-color-scheme: dark)').matches
  const dark = saved?.theme === 'dark' || (saved?.theme !== 'light' && systemDark)
  const root = document.documentElement
  root.lang = language
  root.dir = language === 'ar' ? 'rtl' : 'ltr'
  root.dataset.theme = dark ? 'dark' : 'light'
})()
