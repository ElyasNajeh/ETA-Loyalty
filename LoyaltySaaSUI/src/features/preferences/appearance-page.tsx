import { Check, Languages, Monitor, Moon, Palette, RotateCcw, ShieldCheck, Sun } from 'lucide-react'
import { useId, useState } from 'react'
import { useController } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import * as z from 'zod/mini'
import { toast } from 'sonner'
import { FormField } from '@/components/shared/form-field'
import { LanguageSwitcher } from '@/components/shared/language-switcher'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { useValidatedForm } from '@/lib/forms'
import { usePreferences } from './context'
import {
  accessiblePalette,
  colorPattern,
  defaults,
  paletteColors,
  presets,
  themePalette,
  themes,
  type PaletteColor,
} from './preferences'

const themeIcons = { system: Monitor, light: Sun, dark: Moon }
const colorSchema = z.object({
  color: z.string().check(z.regex(colorPattern, 'validation.hexColor')),
})

export function Component() {
  const { t } = useTranslation()
  const { preferences, update, reset } = usePreferences()
  const [resetVersion, setResetVersion] = useState(0)
  const colorId = useId()
  const form = useValidatedForm(colorSchema, { color: preferences.primary })
  const { field, fieldState } = useController({ name: 'color', control: form.control })

  function chooseColor(color: string) {
    update({ primary: color.toUpperCase() })
    form.reset({ color: color.toUpperCase() })
  }

  function restoreDefaults() {
    reset()
    setResetVersion((version) => version + 1)
    form.reset({ color: defaults.primary })
    // The reset also restores Arabic. Use the Arabic string for the confirmation.
    toast.success(t('appearance.resetDone', { lng: defaults.language }))
  }

  return (
    <>
      <div className="appearance-grid">
        <div className="grid min-w-0 content-start gap-5">
          <section className="settings-panel" aria-labelledby="settings-language">
            <div className="panel-header">
              <span className="section-icon">
                <Languages className="size-5" aria-hidden="true" />
              </span>
              <h2 id="settings-language" className="panel-title self-center">
                {t('language.label')}
              </h2>
            </div>
            <div className="inline-flex">
              <LanguageSwitcher />
            </div>
          </section>
          <section className="settings-panel" aria-labelledby="display-title">
            <div className="panel-header">
              <span className="section-icon">
                <Sun className="size-5" aria-hidden="true" />
              </span>
              <div>
                <h2 className="panel-title" id="display-title">
                  {t('appearance.themeTitle')}
                </h2>
                <p className="panel-description" id="display-description">
                  {t('appearance.themeDescription')}
                </p>
              </div>
            </div>
            <fieldset
              aria-describedby="display-description"
              className="grid min-w-0 grid-cols-3 gap-2 sm:gap-3"
            >
              <legend className="sr-only">{t('appearance.themeTitle')}</legend>
              {themes.map((theme) => {
                const Icon = themeIcons[theme]
                return (
                  <label key={theme} className="block min-w-0 cursor-pointer">
                    <input
                      name="display-mode"
                      type="radio"
                      className="peer sr-only"
                      checked={preferences.theme === theme}
                      onChange={() => update({ theme })}
                    />
                    <span className="theme-choice">
                      <span className="theme-label">
                        <Icon className="size-4 shrink-0" aria-hidden="true" />
                        {t(`appearance.theme.${theme}`)}
                        {preferences.theme === theme && (
                          <Check className="ms-auto size-4 shrink-0" aria-hidden="true" />
                        )}
                      </span>
                    </span>
                  </label>
                )
              })}
            </fieldset>
          </section>
          <section className="settings-panel" aria-labelledby="color-title">
            <div className="panel-header">
              <span className="section-icon">
                <Palette className="size-5" aria-hidden="true" />
              </span>
              <div>
                <h2 id="color-title" className="panel-title">
                  {t('appearance.colorTitle')}
                </h2>
                <p className="panel-description">{t('appearance.colorDescription')}</p>
              </div>
            </div>
            <fieldset className="flex flex-wrap items-start gap-x-4 gap-y-2 sm:gap-x-5">
              <legend className="sr-only">{t('appearance.colors')}</legend>
              {Object.entries(presets).map(([name, color]) => (
                <label
                  className="group grid min-w-10 cursor-pointer justify-items-center gap-1.5 text-xs font-medium text-muted-foreground"
                  key={name}
                >
                  <input
                    type="radio"
                    className="peer sr-only"
                    name="primary-preset"
                    checked={preferences.primary.toUpperCase() === color}
                    onChange={() => chooseColor(color)}
                  />
                  <span className="swatch-ring">
                    <span data-color={name} className="swatch">
                      {preferences.primary.toUpperCase() === color && (
                        <Check className="size-4" aria-hidden="true" />
                      )}
                    </span>
                  </span>
                  {t(`appearance.preset.${name}`)}
                </label>
              ))}
            </fieldset>
            <div className="mt-5 border-t border-border pt-4">
              <FormField
                id={colorId}
                label={t('appearance.custom')}
                error={fieldState.error?.message}
              >
                <div className="color-field">
                  <input
                    type="color"
                    aria-label={t('appearance.colorPicker')}
                    value={preferences.primary}
                    onChange={(event) => chooseColor(event.currentTarget.value)}
                  />
                  <input
                    {...field}
                    id={colorId}
                    dir="ltr"
                    type="text"
                    spellCheck={false}
                    autoComplete="off"
                    aria-invalid={fieldState.invalid || undefined}
                    aria-describedby={fieldState.error ? `${colorId}-error` : undefined}
                    onChange={(event) => {
                      const value = event.currentTarget.value
                      field.onChange(value)
                      if (colorPattern.test(value)) update({ primary: value.toUpperCase() })
                    }}
                  />
                </div>
              </FormField>
            </div>
          </section>
          <section className="settings-panel grid gap-3" aria-labelledby="workspace-colors-title">
            <h2 id="workspace-colors-title" className="panel-title">
              {t('appearance.workspaceColors')}
            </h2>
            <div className="grid gap-3 sm:grid-cols-2">
              {paletteColors.map((color) => (
                <PaletteField key={`${color}-${resetVersion}`} color={color} />
              ))}
            </div>
          </section>
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <ShieldCheck className="size-4 shrink-0" aria-hidden="true" />
              {t('appearance.storage')}
            </p>
            <ConfirmDialog
              trigger={
                <Button variant="ghost">
                  <RotateCcw className="size-4 shrink-0 rtl:-scale-x-100" aria-hidden="true" />
                  {t('appearance.reset')}
                </Button>
              }
              title={t('appearance.resetTitle')}
              description={t('appearance.resetDescription')}
              confirmLabel={t('appearance.reset')}
              onConfirm={restoreDefaults}
            />
          </div>
        </div>
        <aside className="settings-panel appearance-live" aria-labelledby="appearance-live-title">
          <h2 id="appearance-live-title" className="panel-title">
            {t('appearance.livePreview')}
          </h2>
          <p className="panel-description">{t('appearance.liveDescription')}</p>
          <div className="appearance-live-color">
            <span>{t('appearance.colorTitle')}</span>
            <bdi className="font-mono">{preferences.primary}</bdi>
          </div>
          <div className="mt-3 rounded-lg border border-border bg-background p-3 text-foreground">
            <div className="rounded-md border border-border bg-surface p-3">
              <p className="font-semibold text-link">{t('workspace.subscriptions')}</p>
              <p className="text-sm text-muted-foreground">{t('appearance.previewCaption')}</p>
            </div>
          </div>
        </aside>
      </div>
    </>
  )
}

function PaletteField({ color }: { color: PaletteColor }) {
  const { t } = useTranslation()
  const { preferences, effectiveTheme, update } = usePreferences()
  const id = useId()
  const [draft, setDraft] = useState<string>()
  const requested = preferences.palette?.[color]
  const effective = accessiblePalette(preferences, effectiveTheme)[color]
  const colorLabel = t(`appearance.palette.${color}`)
  const error =
    draft !== undefined && !colorPattern.test(draft)
      ? 'validation.hexColor'
      : requested && requested !== effective
        ? 'appearance.contrastFallback'
        : undefined

  function change(value: string) {
    setDraft(value.toUpperCase())
    if (colorPattern.test(value))
      update({ palette: { ...preferences.palette, [color]: value.toUpperCase() } })
  }

  return (
    <FormField id={id} label={colorLabel} error={error}>
      <div className="color-field">
        <input
          type="color"
          value={requested ?? themePalette[effectiveTheme][color]}
          aria-label={t('appearance.pickColor', { color: colorLabel })}
          onChange={(event) => change(event.currentTarget.value)}
        />
        <input
          id={id}
          type="text"
          dir="ltr"
          autoComplete="off"
          spellCheck={false}
          aria-invalid={Boolean(error) || undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          value={draft ?? requested ?? effective}
          onChange={(event) => change(event.currentTarget.value)}
        />
      </div>
    </FormField>
  )
}
