import { useTranslation } from 'react-i18next'
import { ListSelect } from '@/components/shared/list-controls'
import { deliveryProviders, type Provider } from './api'

export function DeliverySelect({
  value,
  change,
}: {
  value?: Provider
  change: (value: Provider) => void
}) {
  const { t } = useTranslation()
  return (
    <ListSelect
      label={t('marketingOwner.deliveryProvider')}
      value={value ?? 'GOOGLE'}
      options={deliveryProviders.map((provider) => [
        provider,
        t(`marketingOwner.provider.${provider}`),
      ])}
      onChange={(next) => {
        const provider = deliveryProviders.find((option) => option === next)
        if (provider) change(provider)
      }}
    />
  )
}
