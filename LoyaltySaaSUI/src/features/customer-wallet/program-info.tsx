import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/button'
import { translatedField } from '@/features/merchants/data-format'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { apiRequest } from '@/lib/api/client'
import { apiResourceUrl } from '@/lib/api/config'
import type { ApiError } from '@/lib/api/errors'
import type { components } from '@/lib/api/generated'
import { formatCurrency, formatInteger } from '@/lib/format'
import type { Language } from '@/features/preferences/preferences'

const weekdays = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
type Program = components['schemas']['PublicProgram']

export function ProgramInfo({
  slug,
  page,
  language,
  onPage,
}: {
  slug: string
  page: number
  language: Language
  onPage: (page: number) => void
}) {
  const { t } = useTranslation()
  const dayLabel = new Intl.DateTimeFormat(language, { weekday: 'long', timeZone: 'UTC' })
  const endpoint = `/public/merchants/${slug}/program`
  const query = useQuery<Program, ApiError>({
    queryKey: ['public-program', slug, page],
    queryFn: ({ signal }) => apiRequest(endpoint, { signal, params: { page } }),
  })
  return (
    <QuerySection query={query}>
      {(program) => {
        const description = translatedField(
          program.description,
          program.description_ar,
          program.description_en,
          language,
        )
        const unit = t(
          program.program_type === 'STAMPS' ? 'monitor.unitStamps' : 'monitor.unitPoints',
        )
        const amount = (value: string) => formatCurrency(value, program.currency, language)
        return (
          <section className="grid min-w-0 gap-4">
            <div
              className="flex min-w-0 items-center gap-3 rounded-xl border border-s-4 border-border p-3"
              style={{ borderInlineStartColor: program.background_color ?? undefined }}
            >
              {program.has_logo && (
                <img
                  src={apiResourceUrl(`${endpoint}/logo`)}
                  className="size-12 shrink-0 rounded-md object-contain"
                  width={48}
                  height={48}
                  alt=""
                />
              )}
              <div className="min-w-0">
                <h2 className="wrap-anywhere text-xl font-bold" dir="auto">
                  {translatedField(program.name, program.name_ar, program.name_en, language)}
                </h2>
                <p className="text-sm text-muted-foreground">
                  {t('monitor.programUnit', { unit })}
                </p>
              </div>
            </div>
            {description && (
              <p className="wrap-anywhere text-sm" dir="auto">
                {description}
              </p>
            )}
            <div className="grid gap-1 text-sm">
              <h3 className="text-base font-semibold">{t('monitor.earning')}</h3>
              <p>
                {t(`monitor.earningMode.${program.earning_mode}`, {
                  unit,
                  units: formatInteger(program.points_per_rule, language),
                  amount: amount(program.purchase_amount_per_rule),
                })}
              </p>
              {program.earning_mode === 'PURCHASE_BASED' && (
                <p>{t(`monitor.rounding.${program.rounding_mode}`)}</p>
              )}
              {/^[0.]+$/.test(program.minimum_purchase_amount) ? null : (
                <p>
                  {t('monitor.minimumPurchase', {
                    amount: amount(program.minimum_purchase_amount),
                  })}
                </p>
              )}
              {program.maximum_points_per_transaction !== null && (
                <p>
                  {t('monitor.maximumPerPurchase', {
                    countText: formatInteger(program.maximum_points_per_transaction, language),
                    unit,
                  })}
                </p>
              )}
              <h3 className="mt-2 text-base font-semibold">{t('monitor.redeeming')}</h3>
              <p>
                {t(
                  program.allow_cross_branch_redemption
                    ? 'monitor.earnAnywhere'
                    : 'monitor.redeemAtBranch',
                  { unit },
                )}
              </p>
            </div>
            {(program.phone || program.email) && (
              <div className="grid gap-1 text-sm">
                <h3 className="text-base font-semibold">{t('monitor.programContact')}</h3>
                {program.phone && (
                  <p>
                    <bdi className="wrap-anywhere">{program.phone}</bdi>
                  </p>
                )}
                {program.email && (
                  <p>
                    <bdi className="wrap-anywhere">{program.email}</bdi>
                  </p>
                )}
              </div>
            )}
            <div className="grid gap-2">
              <h3 className="text-base font-semibold">{t('monitor.participatingBranches')}</h3>
              {program.branches.items.length ? (
                <ul className="grid gap-2">
                  {program.branches.items.map((branch, index) => (
                    <li
                      className="grid gap-1 rounded-lg border border-border p-3 text-sm"
                      key={`${branch.name}/${branch.address}/${index}`}
                    >
                      <h4 dir="auto" className="wrap-anywhere font-semibold">
                        {translatedField(branch.name, branch.name_ar, branch.name_en, language)}
                      </h4>
                      <p dir="auto" className="wrap-anywhere">
                        {translatedField(
                          branch.address,
                          branch.address_ar,
                          branch.address_en,
                          language,
                        )}
                      </p>
                      {branch.phone && <bdi>{branch.phone}</bdi>}
                      {branch.working_hours && (
                        <dl className="mt-1 grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1">
                          {weekdays
                            .filter((day) => branch.working_hours?.[day])
                            .map((day) => {
                              const intervals = branch.working_hours?.[day] ?? []
                              return (
                                <div key={day} className="contents">
                                  <dt>
                                    {dayLabel.format(
                                      new Date(Date.UTC(2024, 0, 1 + weekdays.indexOf(day))),
                                    )}
                                  </dt>
                                  <dd className="text-end">
                                    {intervals.length
                                      ? intervals.map(({ opens, closes }) => (
                                          <bdi className="block" key={opens}>
                                            {opens}–{closes}
                                            {closes < opens && ` (${t('monitor.nextDay')})`}
                                          </bdi>
                                        ))
                                      : t('monitor.closed')}
                                  </dd>
                                </div>
                              )
                            })}
                        </dl>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-sm">{t('monitor.noParticipatingBranches')}</p>
              )}
              {program.branches.total_pages > 1 && (
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" disabled={page <= 1} onClick={() => onPage(page - 1)}>
                    {t('monitor.previousBranches')}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={page >= program.branches.total_pages}
                    onClick={() => onPage(page + 1)}
                  >
                    {t('monitor.nextBranches')}
                  </Button>
                </div>
              )}
            </div>
            <p className="text-sm text-muted-foreground">{t('monitor.programPrivacy')}</p>
          </section>
        )
      }}
    </QuerySection>
  )
}
