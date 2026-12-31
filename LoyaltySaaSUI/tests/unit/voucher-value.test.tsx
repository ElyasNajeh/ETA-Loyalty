import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { VoucherValue } from '@/components/shared/voucher-value'
import { I18nextProvider } from 'react-i18next'
import { createInstance } from 'i18next'
import en from '@/i18n/en/common.json'
import ar from '@/i18n/ar/common.json'

test.each([
  { language: 'en', label: 'Available shopping voucher', amount: '2', dir: 'ltr' },
  { language: 'ar', label: 'القسيمة الشرائية المتاحة', amount: '0', dir: 'rtl' },
] as const)(
  'voucher value is exact and compact in $language',
  async ({ language, label, amount, dir }) => {
    const i18n = createInstance()
    await i18n.init({
      lng: language,
      resources: { en: { translation: en }, ar: { translation: ar } },
      interpolation: { escapeValue: false },
    })
    const view = (value?: { amount: string; currency: string; branch_name: string }) => (
      <I18nextProvider i18n={i18n}>
        <div dir={dir}>
          <VoucherValue language={language} value={value} />
        </div>
      </I18nextProvider>
    )
    const { rerender } = render(view({ amount, currency: 'ILS', branch_name: 'Repeated branch' }))
    const output = screen.getByText(`${label} =`)
    expect(output.querySelector('bdi')?.textContent).toBe(
      new Intl.NumberFormat(language === 'ar' ? 'ar-PS' : 'en-US', {
        style: 'currency',
        currency: 'ILS',
        minimumFractionDigits: 0,
      }).format(Number(amount)),
    )
    expect(output).not.toHaveTextContent('Repeated branch')
    expect(output.closest('[dir]')).toHaveAttribute('dir', dir)
    rerender(view())
    expect(screen.queryByText(`${label} =`)).not.toBeInTheDocument()
  },
)
