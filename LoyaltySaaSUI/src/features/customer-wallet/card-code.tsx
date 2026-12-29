import { Copy } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'

export function CardCode({ code }: { code?: string | null }) {
  const { t } = useTranslation()
  const [feedback, setFeedback] = useState<{
    code: string
    key: 'cardCodeCopied' | 'cardCodeCopyFailed'
  }>()
  if (!code || !/^[a-f0-9]{32}$/.test(code)) return null

  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value)
      setFeedback({ code: value, key: 'cardCodeCopied' })
    } catch {
      setFeedback({ code: value, key: 'cardCodeCopyFailed' })
    }
  }

  return (
    <div className="grid min-w-0 gap-1">
      <span className="text-sm font-semibold">{t('monitor.cardCode')}</span>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <bdi className="font-mono text-sm wrap-anywhere select-all">{code}</bdi>
        <Button
          variant="outline"
          className="size-11 p-0"
          aria-label={t('monitor.copyCardCode')}
          onClick={() => void copy(code)}
        >
          <Copy aria-hidden="true" />
        </Button>
      </div>
      <span role="status" className="text-xs">
        {feedback?.code === code ? t(`monitor.${feedback.key}`) : null}
      </span>
    </div>
  )
}
