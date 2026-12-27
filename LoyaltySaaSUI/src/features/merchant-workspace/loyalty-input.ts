export const validRulePoints = (value: string) =>
  /^\d{1,10}$/.test(value) && Number(value) > 0 && Number(value) <= 2_147_483_647

export const validPurchaseAmount = (value: string) => /^\d{1,14}(?:\.\d{1,4})?$/.test(value)

export function amountUnits(value: string) {
  const [whole, fraction = ''] = value.split('.')
  return BigInt(`${whole}${fraction.padEnd(4, '0')}`)
}
