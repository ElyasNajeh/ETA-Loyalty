import { useTranslation } from 'react-i18next'
import type { CSSProperties } from 'react'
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
  const firstRow =
    positions > 1 && (positions > 5 || style?.layout === 'two_rows')
      ? Math.ceil(positions / 2)
      : positions
  const rows = firstRow < positions ? [firstRow, positions - firstRow] : [firstRow]
  const layout: CSSProperties & { '--stamp-gap': string } = {
    '--stamp-gap': `${(style?.spacing_percent ?? 20) / 4}px`,
  }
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
      <div
        aria-hidden="true"
        className="grid justify-items-center gap-[var(--stamp-gap)]"
        style={layout}
      >
        {rows.map((length, row) => (
          <div key={row} className="flex max-w-full justify-center gap-[var(--stamp-gap)]">
            {Array.from({ length }, (_, column) => {
              const index = row === 0 ? column : firstRow + column
              const Icon = stampIcons[icons[index % icons.length] ?? 'stamp']
              const collected = BigInt(index) < balance
              return (
                <span
                  key={index}
                  className={`grid aspect-square w-8 min-w-0 place-items-center border sm:w-10 ${style?.shape === 'rounded_square' ? 'rounded-lg' : 'rounded-full'} ${collected ? 'border-2' : ''}`}
                  style={{
                    color: collected ? style?.earned_color : style?.unearned_color,
                    borderColor: style?.border_color ?? 'currentColor',
                    backgroundColor: style?.background_color ?? undefined,
                  }}
                >
                  {image ? (
                    <img
                      src={image}
                      alt=""
                      className={`aspect-square object-contain ${collected ? '' : 'opacity-55 grayscale'}`}
                      style={{ width: `${style?.icon_size_percent ?? 65}%` }}
                    />
                  ) : (
                    <Icon
                      className="h-auto"
                      style={{ width: `${style?.icon_size_percent ?? 65}%` }}
                    />
                  )}
                </span>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}
