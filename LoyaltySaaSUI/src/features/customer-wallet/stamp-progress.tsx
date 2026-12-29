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
  threshold?: bigint
  language: Language
  style?: components['schemas']['StampStyle'] | null
  image?: string
}) {
  const { t } = useTranslation()
  const positions = style?.visible_positions ?? 10
  const icons = style?.icons.length ? style.icons : (['stamp'] as const)
  const label =
    threshold && threshold > 0n
      ? t('monitor.stampProgress', {
          balance: formatInteger(String(balance), language),
          goal: formatInteger(String(threshold), language),
        })
      : t('monitor.stampBalance', { points: formatInteger(String(balance), language) })

  return (
    <div className="grid gap-2">
      <p className="text-sm">{label}</p>
      <div aria-hidden="true" className="flex flex-wrap justify-center gap-1.5">
        {Array.from({ length: positions }, (_, index) => {
          const Icon = stampIcons[icons[index % icons.length] ?? 'stamp']
          const collected = BigInt(index) < balance
          return (
            <span
              key={index}
              className={`grid size-8 place-items-center rounded-lg border-2 sm:size-10 ${collected ? 'border-current' : 'border-dashed opacity-75'}`}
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
    </div>
  )
}
