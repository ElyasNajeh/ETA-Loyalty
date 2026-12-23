import { Languages } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { usePreferences } from '@/features/preferences/context'

export function LanguageSwitcher() {
  const { t } = useTranslation()
  const { preferences, update } = usePreferences()
  const language = preferences.language === 'ar' ? 'en' : 'ar'
  return (
    <Button
      variant="ghost"
      title={t(`language.switchTo.${language}`)}
      className="min-w-21 gap-1.5 px-2 text-xs active:bg-muted"
      onClick={() => update({ language })}
    >
      <Languages className="size-4 shrink-0" aria-hidden="true" />
      <span lang={language}>{t(`language.${language}`)}</span>
    </Button>
  )
}
