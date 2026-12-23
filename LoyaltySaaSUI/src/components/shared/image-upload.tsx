import { ImagePlus } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'

export function ImageUpload({
  value,
  onChange,
  disabled,
}: {
  value: File | null
  onChange: (file: File | null) => void
  disabled?: boolean
}) {
  const { t } = useTranslation()
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const [error, setError] = useState<string>()
  const [preview, setPreview] = useState<{ file: File; url?: string }>()
  const image = preview?.file === value ? preview.url : undefined
  useEffect(() => {
    if (!value) return
    const url = URL.createObjectURL(value)
    const loader = new Image()
    let cancelled = false
    loader.onload = () => {
      if (!cancelled) setPreview({ file: value, url })
    }
    loader.onerror = () => {
      if (!cancelled) setPreview({ file: value })
    }
    loader.src = url
    return () => {
      cancelled = true
      URL.revokeObjectURL(url)
    }
  }, [value])
  return (
    <div className="grid min-w-0 gap-2 rounded-xl border border-border p-3">
      <label htmlFor={id} className="flex items-center gap-2 text-sm font-semibold">
        <ImagePlus className="size-4" aria-hidden="true" />
        {t('manage.logo')}
      </label>
      <input
        ref={input}
        id={id}
        className="min-h-11 w-full min-w-0 cursor-pointer text-sm file:me-2 file:min-h-10 file:rounded-md file:border-0 file:bg-muted file:px-2 file:font-semibold"
        type="file"
        disabled={disabled}
        accept="image/png,image/jpeg,.png,.jpg,.jpeg"
        aria-describedby={error ? `${id}-error` : `${id}-hint`}
        onChange={(event) => {
          const file = event.currentTarget.files?.item(0)
          if (!file) return
          setError(undefined)
          if (file.size > 4 * 1024 * 1024 || !file.size) setError('manage.logoSize')
          else if (
            !['image/png', 'image/jpeg'].includes(file.type) &&
            (file.type || !/\.(png|jpe?g)$/i.test(file.name))
          )
            setError('manage.logoFormat')
          else onChange(file)
          event.currentTarget.value = ''
        }}
      />
      <p id={`${id}-hint`} className="text-xs text-muted-foreground">
        {t('manage.logoHint')}
      </p>
      {error && (
        <p id={`${id}-error`} role="alert" className="text-sm text-danger">
          {t(error)}
        </p>
      )}
      {value && preview?.file === value && !image && (
        <p role="status" className="text-sm text-muted-foreground">
          {t('manage.logoPreviewUnavailable')}
        </p>
      )}
      {value && (
        <div className="flex flex-wrap items-center gap-2">
          {image && (
            <img
              src={image}
              alt={t('manage.logoPreview')}
              width={56}
              height={56}
              className="size-14 object-contain"
            />
          )}
          <span className="wrap-anywhere text-sm" dir="auto">
            {value.name}
          </span>
          <Button
            disabled={disabled}
            variant="ghost"
            className="px-2 text-sm"
            onClick={() => {
              onChange(null)
              setError(undefined)
              input.current?.focus()
            }}
          >
            {t('manage.removeSelection')}
          </Button>
        </div>
      )}
    </div>
  )
}
