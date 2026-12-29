import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CreditCard, ScanLine } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { useOutletContext } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { stampIcons } from '@/features/customer-wallet/stamp-icons'
import { StampProgress } from '@/features/customer-wallet/stamp-progress'
import { ImageUpload } from '@/components/shared/image-upload'
import { LoadingButton } from '@/components/shared/loading-button'
import { TextField } from '@/components/shared/text-field'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { Button } from '@/components/ui/button'
import { FormFailure } from '@/features/auth/form-controls'
import { ColorPicker } from '@/features/preferences/color-picker'
import { contrast } from '@/features/preferences/preferences'
import { QuerySection } from '@/features/subscriptions/list-ui'
import type { WorkspaceBranding } from '@/features/workspace/branding'
import { useImagePreview } from '@/hooks/use-image-preview'
import { apiResourceUrl } from '@/lib/api/config'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { businessText, formatInteger } from '@/lib/format'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import { branchOperational, useBranchSubscription, useOwnerApi, type Schema } from './api'

const colors = ['background_color', 'foreground_color', 'label_color'] as const
const title = z.string().check(
  z.refine((value) => {
    const name = value.trim()
    return (
      name.length <= 80 &&
      !Array.from(name).some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)
    )
  }, 'owner.cardTitleInvalid'),
)
const color = z.string().check(z.regex(/^#[a-f0-9]{6}$/i, 'owner.cardColorInvalid'))
const schema = z
  .object({
    card_title_en: title,
    card_title_ar: title,
    notification_title_en: title,
    notification_title_ar: title,
    background_color: color,
    foreground_color: color,
    label_color: color,
  })
  .check(
    z.superRefine((draft, ctx) => {
      if (Boolean(draft.card_title_en.trim()) !== Boolean(draft.card_title_ar.trim()))
        ctx.addIssue({
          code: 'custom',
          path: [draft.card_title_ar.trim() ? 'card_title_en' : 'card_title_ar'],
          message: 'owner.cardTitlePair',
        })
      if (
        Boolean(draft.notification_title_en.trim()) !== Boolean(draft.notification_title_ar.trim())
      )
        ctx.addIssue({
          code: 'custom',
          path: [
            draft.notification_title_ar.trim() ? 'notification_title_en' : 'notification_title_ar',
          ],
          message: 'owner.notificationTitlePair',
        })
    }),
  )
type Draft = z.input<typeof schema>
type Design = Schema['BranchDesignResponse']
type Selection = { file: File | null; reset: boolean }
const unchanged: Selection = { file: null, reset: false }
const maximumUpload = 4 * 1024 * 1024

function values(design: Design): Draft {
  return {
    card_title_en: design.card_title_en ?? '',
    card_title_ar: design.card_title_ar ?? '',
    notification_title_en: design.notification_title?.en ?? '',
    notification_title_ar: design.notification_title?.ar ?? '',
    background_color: design.background_color,
    foreground_color: design.foreground_color,
    label_color: design.label_color,
  }
}

export default function CardDesign({ branchId }: { branchId: string }) {
  const api = useOwnerApi()
  const branch = useBranchSubscription(branchId)
  const endpoint = `/my/branches/${branchId}/card-design`
  const key = [...api.key, 'card-design', branchId]
  const query = useQuery<Design, ApiError>({
    queryKey: key,
    queryFn: ({ signal }) => api.request(endpoint, { signal }),
  })
  return (
    <QuerySection query={query}>
      {(design) => (
        <Editor
          design={design}
          endpoint={endpoint}
          queryKey={key}
          editable={Boolean(branch.data && branchOperational(branch.data))}
        />
      )}
    </QuerySection>
  )
}

function Editor({
  design,
  endpoint,
  queryKey,
  editable,
}: {
  design: Design
  endpoint: string
  queryKey: readonly unknown[]
  editable: boolean
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const form = useValidatedForm(schema, values(design))
  const draft = useWatch({ control: form.control, defaultValue: values(design) })
  const [logo, setLogo] = useState<Selection>(unchanged)
  const [strip, setStrip] = useState<Selection>(unchanged)
  const [stamp, setStamp] = useState<Selection>(unchanged)
  const initialStyle: Schema['StampStyle'] = design.stamp_style ?? {
    icons: ['stamp'],
    earned_color: '#1E3A5F',
    unearned_color: '#64748B',
    visible_positions: 10,
    shape: 'circle',
    layout: 'balanced',
    spacing_percent: 20,
    icon_size_percent: 65,
  }
  const [stampStyle, setStampStyle] = useState(initialStyle)
  const stampPositions = stampStyle.visible_positions ?? 10
  const stampDirty = JSON.stringify(stampStyle) !== JSON.stringify(initialStyle)
  const branding = useOutletContext<WorkspaceBranding>()
  const inherited = useQuery<Schema['DesignResponse'], ApiError>({
    queryKey: [...api.key, 'card-design', 'merchant-default'],
    enabled: strip.reset,
    queryFn: ({ signal }) => api.request('/my/merchant/card-design', { signal }),
  })
  const [failure, setFailure] = useState<ApiError>()
  const [pending, setPending] = useState(false)
  const lock = useSubmissionLock()
  const logoPreview = useImagePreview(logo.file)
  const stripPreview = useImagePreview(strip.file)
  const stampPreview = useImagePreview(stamp.file)
  const tooLarge =
    (logo.file?.size ?? 0) + (strip.file?.size ?? 0) + (stamp.file?.size ?? 0) > maximumUpload
  const dirty =
    form.formState.isDirty ||
    Boolean(
      logo.file ||
      logo.reset ||
      strip.file ||
      strip.reset ||
      stamp.file ||
      stamp.reset ||
      stampDirty,
    )
  const titleAr = draft.card_title_ar?.trim()
  const titleEn = draft.card_title_en?.trim()
  const cardTitle = businessText(
    { ar: titleAr, en: titleEn, legacy: design.card_title },
    api.language,
  )?.text
  const background = draft.background_color ?? design.background_color
  const foreground = draft.foreground_color ?? design.foreground_color
  const label = draft.label_color ?? design.label_color
  const googleText = contrast(background, '#FFFFFF') >= 4.5 ? '#FFFFFF' : '#111827'
  const image = (kind: 'logo' | 'strip' | 'stamp') =>
    `${apiResourceUrl(`${endpoint}/images/${kind}`)}?v=${encodeURIComponent(design.updated_at)}`
  const defaultLogo = branding?.ownerMerchant?.logo
    ? apiResourceUrl('/my/merchant/logo')
    : undefined
  const defaultStrip = inherited.data?.has_strip_image
    ? apiResourceUrl('/my/merchant/card-design/strip-image')
    : undefined
  const assets = {
    logo: logo.file
      ? logoPreview?.url
      : logo.reset
        ? defaultLogo
        : design.has_logo
          ? image('logo')
          : undefined,
    strip: strip.file
      ? stripPreview?.url
      : strip.reset
        ? defaultStrip
        : design.has_strip_image
          ? image('strip')
          : undefined,
  }

  async function save(input: Draft) {
    if (!editable || !dirty || tooLarge) return
    await lock(async () => {
      setPending(true)
      setFailure(undefined)
      try {
        const changes: Schema['BranchDesignChanges'] = {
          background_color: input.background_color,
          foreground_color: input.foreground_color,
          label_color: input.label_color,
          remove_logo: logo.reset,
          remove_strip: strip.reset,
          remove_stamp: stamp.reset,
          ...(stampDirty && { stamp_style: stampStyle }),
        }
        if (form.formState.dirtyFields.card_title_ar || form.formState.dirtyFields.card_title_en) {
          changes.card_title_ar = input.card_title_ar.trim() || null
          changes.card_title_en = input.card_title_en.trim() || null
        }
        if (
          form.formState.dirtyFields.notification_title_ar ||
          form.formState.dirtyFields.notification_title_en
        ) {
          const en = input.notification_title_en.trim()
          const ar = input.notification_title_ar.trim()
          changes.notification_title = en && ar ? { en, ar } : null
        }
        const body = new FormData()
        body.set('data', JSON.stringify(changes))
        if (logo.file) body.set('logo', logo.file)
        if (strip.file) body.set('strip', strip.file)
        if (stamp.file) body.set('stamp', stamp.file)
        const saved = await api.request<Design>(endpoint, { method: 'PUT', data: body })
        cache.setQueryData(queryKey, saved)
        form.reset(values(saved))
        setLogo(unchanged)
        setStrip(unchanged)
        setStamp(unchanged)
        void cache.invalidateQueries({ queryKey: [...api.key, 'wallet'] })
        toast.success(t('owner.cardSaved'))
      } catch (cause) {
        const error = normalizeApiError(cause)
        if (error.kind !== 'cancelled' && !mapFieldErrors(error, schemaFields, form.setError))
          setFailure(error)
      } finally {
        setPending(false)
      }
    })
  }
  return (
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)]">
      <form
        className="workspace-panel grid min-w-0 gap-4"
        noValidate
        onSubmit={(event) => void form.handleSubmit(save)(event)}
      >
        <UnsavedChanges dirty={dirty || pending} pending={pending} watchSearch />
        <div className="grid gap-1">
          <h2 className="text-lg font-bold">{t('owner.cardTab.design')}</h2>
          <p className="text-sm text-muted-foreground">
            {t(design.customized ? 'owner.cardCustomized' : 'owner.cardInherited')}
          </p>
          {!editable && <p className="text-sm">{t('owner.branchOperationsUnavailable')}</p>}
        </div>
        <FormFailure error={failure} />
        <fieldset className="grid min-w-0 gap-3" disabled={!editable || pending}>
          {titleFields.map((name) => (
            <TextField
              key={name}
              label={t(`owner.cardField.${name}`)}
              field={form.register(name)}
              error={form.formState.errors[name]?.message}
            />
          ))}
          {colors.map((key) => (
            <ColorPicker
              key={key}
              label={t(`owner.cardField.${key}`)}
              value={draft[key] ?? design[key]}
              onChange={(value) =>
                form.setValue(key, value, { shouldDirty: true, shouldValidate: true })
              }
            />
          ))}
          {(contrast(background, foreground) < 4.5 || contrast(background, label) < 4.5) && (
            <p role="status" className="text-sm text-danger">
              {t('owner.cardContrast')}
            </p>
          )}
          <CardAsset
            kind="logo"
            selection={logo}
            change={setLogo}
            custom={design.has_custom_logo}
          />
          <CardAsset
            kind="strip"
            selection={strip}
            change={setStrip}
            custom={design.has_custom_strip}
          />
          {design.program_type === 'STAMPS' && (
            <fieldset className="grid min-w-0 gap-3 rounded-lg border border-border p-3">
              <legend className="font-semibold">{t('owner.stampArtwork')}</legend>
              <p className="text-sm text-muted-foreground">{t('owner.stampArtworkHelp')}</p>
              <label className="grid gap-1 text-sm font-semibold">
                {t('owner.stampPositions')}
                <select
                  className="auth-input"
                  value={stampPositions}
                  onChange={(event) =>
                    setStampStyle({
                      ...stampStyle,
                      visible_positions: Number(event.currentTarget.value),
                    })
                  }
                >
                  {Array.from({ length: 12 }, (_, index) => (
                    <option key={index + 1} value={index + 1}>
                      {formatInteger(index + 1, api.language)}
                    </option>
                  ))}
                </select>
              </label>
              <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                {(Object.keys(stampIcons) as Array<keyof typeof stampIcons>).map((key) => {
                  const Icon = stampIcons[key]
                  const selected = stampStyle.icons.includes(key)
                  return (
                    <Button
                      key={key}
                      className="min-w-0 px-1"
                      variant={selected ? 'primary' : 'outline'}
                      aria-label={t(`owner.stampIcon.${key}`)}
                      aria-pressed={selected}
                      disabled={
                        selected ? stampStyle.icons.length === 1 : stampStyle.icons.length >= 6
                      }
                      onClick={() =>
                        setStampStyle({
                          ...stampStyle,
                          icons: selected
                            ? stampStyle.icons.filter((icon) => icon !== key)
                            : [...stampStyle.icons, key],
                        })
                      }
                    >
                      <Icon className="size-5" aria-hidden="true" />
                    </Button>
                  )
                })}
              </div>
              <ColorPicker
                label={t('owner.stampEarnedColor')}
                value={stampStyle.earned_color}
                onChange={(value) => setStampStyle({ ...stampStyle, earned_color: value })}
              />
              <ColorPicker
                label={t('owner.stampUnearnedColor')}
                value={stampStyle.unearned_color}
                onChange={(value) => setStampStyle({ ...stampStyle, unearned_color: value })}
              />
              <details className="rounded-md border border-border p-3">
                <summary className="cursor-pointer font-medium">{t('owner.stampAdvanced')}</summary>
                <div className="mt-3 grid gap-3 sm:grid-cols-2">
                  <label className="grid gap-1 text-sm">
                    {t('owner.stampShape')}
                    <select
                      className="auth-input"
                      value={stampStyle.shape ?? 'circle'}
                      onChange={({ currentTarget }) =>
                        setStampStyle({
                          ...stampStyle,
                          shape:
                            currentTarget.value === 'rounded_square' ? 'rounded_square' : 'circle',
                        })
                      }
                    >
                      <option value="circle">{t('owner.stampCircle')}</option>
                      <option value="rounded_square">{t('owner.stampRoundedSquare')}</option>
                    </select>
                  </label>
                  <label className="grid gap-1 text-sm">
                    {t('owner.stampLayout')}
                    <select
                      className="auth-input"
                      value={stampStyle.layout ?? 'balanced'}
                      onChange={({ currentTarget }) =>
                        setStampStyle({
                          ...stampStyle,
                          layout: currentTarget.value === 'two_rows' ? 'two_rows' : 'balanced',
                        })
                      }
                    >
                      <option value="balanced">{t('owner.stampBalanced')}</option>
                      <option value="two_rows">{t('owner.stampTwoRows')}</option>
                    </select>
                  </label>
                  {(['background_color', 'border_color'] as const).map((field) => (
                    <div key={field} className="grid gap-2">
                      <ColorPicker
                        label={t(
                          field === 'background_color'
                            ? 'owner.stampBackground'
                            : 'owner.stampBorder',
                        )}
                        value={
                          stampStyle[field] ??
                          (field === 'background_color' ? background : stampStyle.earned_color)
                        }
                        onChange={(value) => setStampStyle({ ...stampStyle, [field]: value })}
                      />
                      {stampStyle[field] && (
                        <Button
                          variant="ghost"
                          onClick={() => setStampStyle({ ...stampStyle, [field]: null })}
                        >
                          {t('owner.stampResetColor')}
                        </Button>
                      )}
                    </div>
                  ))}
                  {(
                    [
                      {
                        field: 'spacing_percent',
                        min: 10,
                        max: 30,
                        initial: 20,
                        label: 'owner.stampSpacing',
                      },
                      {
                        field: 'icon_size_percent',
                        min: 45,
                        max: 85,
                        initial: 65,
                        label: 'owner.stampIconSize',
                      },
                    ] as const
                  ).map(({ field, min, max, initial, label }) => (
                    <label key={field} className="grid gap-1 text-sm">
                      {t(label)} · {formatInteger(stampStyle[field] ?? initial, api.language)}%
                      <input
                        type="range"
                        min={min}
                        max={max}
                        value={stampStyle[field] ?? initial}
                        onChange={({ currentTarget }) =>
                          setStampStyle({ ...stampStyle, [field]: currentTarget.valueAsNumber })
                        }
                      />
                    </label>
                  ))}
                </div>
              </details>
              <CardAsset
                kind="stamp"
                selection={stamp}
                change={setStamp}
                custom={Boolean(design.has_stamp_image)}
              />
            </fieldset>
          )}
          {tooLarge && (
            <p role="alert" className="text-sm text-danger">
              {t('owner.cardUploadLimit')}
            </p>
          )}
        </fieldset>
        {editable && (
          <LoadingButton
            type="submit"
            className="justify-self-start"
            pending={pending}
            disabled={!dirty || tooLarge}
          >
            {t('owner.saveLoyalty')}
          </LoadingButton>
        )}
        <p className="text-sm text-muted-foreground">{t('owner.cardPropagation')}</p>
      </form>
      <section className="workspace-panel grid min-w-0 gap-4">
        <h2 className="text-lg font-bold">{t('owner.cardPreview')}</h2>
        <p className="text-sm text-muted-foreground">{t('owner.cardPreviewHelp')}</p>
        <CardSample
          title={t('owner.cardTab.apple')}
          cardTitle={cardTitle}
          background={background}
          foreground={foreground}
          label={label}
          {...assets}
          sample={formatInteger(12, api.language)}
          stamps={design.program_type === 'STAMPS'}
        />
        <CardSample
          title={t('owner.cardTab.google')}
          cardTitle={cardTitle}
          background={background}
          foreground={googleText}
          label={googleText}
          {...assets}
          sample={formatInteger(12, api.language)}
          stamps={design.program_type === 'STAMPS'}
        />
        <p className="text-sm text-muted-foreground">{t('owner.cardGoogleAppearance')}</p>
        {design.program_type === 'STAMPS' && (
          <StampProgress
            balance={BigInt(Math.ceil(stampPositions / 2))}
            threshold={design.stamp_threshold ? BigInt(design.stamp_threshold) : undefined}
            language={api.language}
            style={stampStyle}
            image={
              stampPreview?.url ??
              (!stamp.reset && design.has_stamp_image ? image('stamp') : undefined)
            }
          />
        )}
      </section>
    </div>
  )
}

const titleFields = [
  'card_title_ar',
  'card_title_en',
  'notification_title_ar',
  'notification_title_en',
] as const
const schemaFields = [...titleFields, ...colors] as const

function CardAsset({
  kind,
  selection,
  change,
  custom,
}: {
  kind: 'logo' | 'strip' | 'stamp'
  selection: Selection
  change: (selection: Selection) => void
  custom: boolean
}) {
  const { t } = useTranslation()
  return (
    <div className="grid gap-2">
      <ImageUpload
        label={t(`owner.cardField.${kind}`)}
        value={selection.file}
        onChange={(file) => change({ file, reset: false })}
      />
      {custom && !selection.file && (
        <Button
          className="justify-self-start"
          variant="ghost"
          onClick={() => change({ file: null, reset: !selection.reset })}
        >
          {t(selection.reset ? 'owner.cardUndoReset' : 'owner.cardUseDefaultImage')}
        </Button>
      )}
    </div>
  )
}

function CardSample({
  title,
  cardTitle,
  background,
  foreground,
  label,
  logo,
  strip,
  sample,
  stamps,
}: {
  title: ReactNode
  cardTitle?: string
  background: string
  foreground: string
  label: string
  logo?: string
  strip?: string
  sample: string
  stamps: boolean
}) {
  const { t } = useTranslation()
  return (
    <figure className="mx-auto grid w-full max-w-sm min-w-0 gap-2">
      <figcaption className="text-sm font-semibold">{title}</figcaption>
      <div
        className="grid min-w-0 gap-3 rounded-2xl border border-border p-4"
        style={{ backgroundColor: background, color: foreground }}
      >
        <div className="flex min-w-0 items-center gap-3">
          {logo ? (
            <img src={logo} alt="" className="size-10 shrink-0 rounded-md object-contain" />
          ) : (
            <CreditCard className="size-7 shrink-0" aria-hidden="true" />
          )}
          <strong className="wrap-anywhere" dir="auto">
            {cardTitle}
          </strong>
        </div>
        {strip && (
          <img src={strip} alt="" className="aspect-[3/1] w-full rounded-lg object-cover" />
        )}
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-sm" style={{ color: label }}>
              {t(stamps ? 'owner.cardPreviewStampBalance' : 'owner.cardPreviewBalance')}
            </p>
            <p className="text-2xl font-bold">
              <bdi>{sample}</bdi>
            </p>
          </div>
          <ScanLine className="size-10" role="img" aria-label={t('owner.cardBarcodePlaceholder')} />
        </div>
      </div>
    </figure>
  )
}
