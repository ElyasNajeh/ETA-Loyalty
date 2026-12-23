import { useTranslation } from 'react-i18next'
import etaImage from '@/assets/eta-mark.webp'

export function EtaMark() {
  const { t } = useTranslation()
  return (
    <img
      src={etaImage}
      alt={t('brand.eta')}
      width="44"
      height="44"
      className="size-11 shrink-0 rounded-xl object-contain"
    />
  )
}
