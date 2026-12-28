import { useTranslation } from 'react-i18next'
import type { Language } from '@/features/preferences/preferences'
import type { components } from '@/lib/api/generated'
import { formatInteger } from '@/lib/format'

import { stampIcons } from './stamp-icons'

export function StampProgress({
  balance,
  threshold,
  language,
  style,
  image,
}: {
  balance: bigint
  threshold: bigint
  language: Language
  style?: components['schemas']['StampStyle'] | null
  image?: string
}) {
  const { t } = useTranslation()
  if (threshold <= 0n) return null
  const earned = balance < threshold ? balance : threshold
  const icons = style?.icons.length ? style.icons : (['stamp'] as const)
  const label = t('monitor.stampProgress', {
    balance: formatInteger(String(balance), language),
    goal: formatInteger(String(threshold), language),
  })

  return (
    <div className="grid gap-2">
      <p className="text-sm">{label}</p>
      {threshold <= 20n ? (
        <div aria-hidden="true" className="grid grid-cols-5 gap-1.5">
          {Array.from({ length: Number(threshold) }, (_, index) => {
            const Icon = stampIcons[icons[index % icons.length] ?? 'stamp']
            const collected = index < Number(earned)
            return (
              <span
                key={index}
                className={`grid aspect-square max-w-11 place-items-center rounded-lg border-2 ${collected ? 'border-current' : 'border-dashed opacity-75'}`}
                style={{
                  color: collected ? style?.earned_color : style?.unearned_color,
                }}
              >
                {image && collected ? (
                  <img src={image} alt="" className="size-5 object-contain" />
                ) : (
                  <Icon className="size-4" />
                )}
              </span>
            )
          })}
        </div>
      ) : (
        <progress
          className="h-2 w-full accent-primary"
          max={100}
          value={Number((earned * 100n) / threshold)}
          aria-label={label}
        />
      )}
    </div>
  )
}
