import { Moon, Sun } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { usePreferences } from '@/features/preferences/context'
import { LanguageSwitcher } from './language-switcher'

export function AppearanceControls() {
  const { t } = useTranslation()
  const { effectiveTheme, update } = usePreferences()
  const nextTheme = effectiveTheme === 'light' ? 'dark' : 'light'
  const Icon = nextTheme === 'dark' ? Moon : Sun
  const label = t(`appearance.switchTo.${nextTheme}`)
  return (
    <div className="flex shrink-0 items-center gap-1">
      <LanguageSwitcher />
      <Button
        variant="ghost"
        aria-label={label}
        title={label}
        className="theme-toggle w-11 px-0 active:bg-muted"
        onClick={() => update({ theme: nextTheme })}
      >
        <Icon className="size-[1.125rem]" aria-hidden="true" />
      </Button>
    </div>
  )
}
