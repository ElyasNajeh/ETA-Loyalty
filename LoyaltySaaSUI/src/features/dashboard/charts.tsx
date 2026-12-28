import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { useTranslation } from 'react-i18next'
import { usePreferences } from '@/features/preferences/context'
import type { components } from '@/lib/api/generated'
import { businessTimeZone, formatCurrency, formatDate, formatInteger } from '@/lib/format'

type Series = components['schemas']['Series']

export default function Trend({ series, unit }: { series: Series[]; unit?: 'POINTS' | 'STAMPS' }) {
  const { t } = useTranslation()
  const metricLabel = (metric: string) =>
    t(
      unit === 'STAMPS' && metric === 'earned_points'
        ? 'owner.earnedStamps'
        : unit === 'STAMPS' && metric === 'redeemed_points'
          ? 'owner.redeemedStamps'
          : `dashboard.metric.${metric}`,
    )
  const {
    preferences: { language },
  } = usePreferences()
  const buckets = new Map<number, Record<string, number | string>>()
  for (const line of series) {
    for (const { bucket, value } of line.points) {
      const time = Date.parse(bucket)
      const row = buckets.get(time) ?? { time }
      row[line.metric] = value
      buckets.set(time, row)
    }
  }
  const rows = [...buckets.values()].sort((left, right) => Number(left.time) - Number(right.time))
  const currency = series.some((line) => line.points.some((point) => point.currency === 'USD'))
  const operations = series.some(
    ({ metric }) => metric === 'paid_activations' || metric === 'renewals',
  )
  const compact = new Intl.NumberFormat(language, { notation: 'compact', maximumFractionDigits: 1 })
  const shortDate = new Intl.DateTimeFormat(language, {
    timeZone: businessTimeZone,
    ...(series[0]?.granularity === 'hour'
      ? { hour: 'numeric', minute: '2-digit' }
      : series[0]?.granularity === 'month'
        ? { month: 'short', year: '2-digit' }
        : { month: 'short', day: 'numeric' }),
  })
  const date = (time: number) =>
    formatDate(new Date(time).toISOString(), language, series[0]?.granularity === 'hour')
  const exact = (value: number | string | undefined) =>
    value === undefined
      ? '—'
      : currency
        ? formatCurrency(String(value), 'USD', language)
        : formatInteger(value, language)
  if (rows.length === 0)
    return <p className="text-sm text-muted-foreground">{t('dashboard.empty')}</p>
  return (
    <div className="grid min-w-0 gap-2">
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs font-medium">
        {series.map(({ metric }, index) => (
          <span key={metric} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="w-4 border-t-2"
              style={{
                borderColor: index === 0 ? 'var(--link)' : 'var(--foreground)',
                borderStyle:
                  index === 0 || operations ? 'solid' : index === 1 ? 'dashed' : 'dotted',
              }}
            />
            {metricLabel(metric)}
          </span>
        ))}
      </div>
      <div className="h-48 min-w-0 text-xs sm:h-60 xl:h-64" aria-hidden="true" dir="ltr">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={rows}
            margin={{ top: 12, left: 3, right: 12, bottom: 4 }}
            accessibilityLayer={false}
          >
            <CartesianGrid stroke="var(--border)" vertical={false} />
            <XAxis
              dataKey="time"
              type={operations ? 'category' : 'number'}
              domain={['dataMin', 'dataMax']}
              tickFormatter={(value: number) => shortDate.format(value)}
              reversed={language === 'ar'}
              minTickGap={22}
              tick={{ fill: 'var(--muted-foreground)' }}
            />
            <YAxis
              tick={{ fill: 'var(--muted-foreground)' }}
              width={50}
              allowDecimals={currency}
              tickFormatter={(value: number) => compact.format(value)}
              orientation={language === 'ar' ? 'right' : 'left'}
            />
            <Tooltip
              content={({ active, label }) => {
                const row = buckets.get(Number(label))
                if (!active || !row) return null
                return (
                  <div
                    dir={language === 'ar' ? 'rtl' : 'ltr'}
                    className="rounded-lg border border-border bg-surface px-3 py-2 text-sm"
                  >
                    <strong>{date(Number(label))}</strong>
                    {series.map(({ metric }) => (
                      <div key={metric}>
                        {metricLabel(metric)} <bdi>{exact(row[metric])}</bdi>
                      </div>
                    ))}
                  </div>
                )
              }}
            />
            {series.map(({ metric }, index) =>
              operations ? (
                <Bar
                  key={metric}
                  dataKey={metric}
                  name={metric}
                  maxBarSize={40}
                  radius={[3, 3, 0, 0]}
                  fill={index === 0 ? 'var(--link)' : 'var(--foreground)'}
                  isAnimationActive={false}
                />
              ) : (
                <Line
                  key={metric}
                  type="linear"
                  dataKey={(row: Record<string, number | string>) =>
                    row[metric] === undefined ? null : Number(row[metric])
                  }
                  name={metric}
                  stroke={index === 0 ? 'var(--link)' : 'var(--foreground)'}
                  strokeDasharray={index === 0 ? undefined : index === 1 ? '4 3' : '1 4'}
                  strokeWidth={2}
                  dot={rows.length <= 12}
                  isAnimationActive={false}
                />
              ),
            )}
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      {series.some((line) => line.truncated) && (
        <p className="text-sm text-muted-foreground">{t('dashboard.recentBuckets')}</p>
      )}
      <details className="min-w-0 text-sm">
        <summary className="cursor-pointer font-medium text-link">{t('dashboard.values')}</summary>
        <div className="overflow-x-auto">
          <table className="w-full text-start">
            <thead>
              <tr>
                <th className="p-2 text-start" scope="col">
                  {t('dashboard.date')}
                </th>
                {series.map(({ metric }) => (
                  <th key={metric} className="p-2 text-start" scope="col">
                    {metricLabel(metric)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.time} className="border-t border-border">
                  <th className="p-2 text-start font-medium" scope="row">
                    {date(Number(row.time))}
                  </th>
                  {series.map(({ metric }) => (
                    <td key={metric} className="p-2">
                      <bdi>{exact(row[metric])}</bdi>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  )
}
