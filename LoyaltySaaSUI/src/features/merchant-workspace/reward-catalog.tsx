import { Gift } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { formatInteger } from '@/lib/format'
import type { Language } from '@/features/preferences/preferences'

export function RewardCard({
  name,
  description,
  points,
  unit,
  image,
  status,
  actions,
  language,
}: {
  name: string
  description?: string | null
  points?: string | number
  unit?: 'POINTS' | 'STAMPS'
  image?: string
  status: ReactNode
  actions?: ReactNode
  language: Language
}) {
  const { t } = useTranslation()
  return (
    <article className="grid min-w-0 gap-3">
      {image ? (
        <img
          src={image}
          loading="lazy"
          alt=""
          className="aspect-[2/1] w-full rounded-lg bg-muted object-cover"
        />
      ) : (
        <div
          className="grid aspect-[2/1] place-items-center rounded-lg bg-muted text-muted-foreground"
          aria-hidden="true"
        >
          <Gift className="size-9" />
        </div>
      )}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="wrap-anywhere text-base font-bold" dir="auto">
          {name || t('monitor.rewardName')}
        </h3>
        {status}
      </div>
      {description && (
        <p className="wrap-anywhere text-sm text-muted-foreground" dir="auto">
          {description}
        </p>
      )}
      {points !== undefined && (
        <p className="text-sm font-semibold">
          {t(unit === 'STAMPS' ? 'monitor.stampsRequired' : 'monitor.pointsRequired', {
            points: formatInteger(points, language),
          })}
        </p>
      )}
      {actions}
    </article>
  )
}
