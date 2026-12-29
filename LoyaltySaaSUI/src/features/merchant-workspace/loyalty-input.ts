export const validRulePoints = (value: string) =>
  /^\d{1,10}$/.test(value) && Number(value) > 0 && Number(value) <= 2_147_483_647

export const validPurchaseAmount = (value: string) => /^\d{1,14}(?:\.\d{1,4})?$/.test(value)

export function amountUnits(value: string) {
  const [whole, fraction = ''] = value.split('.')
  return BigInt(`${whole}${fraction.padEnd(4, '0')}`)
}
export function transactionLabel(
  kind: string,
  unit?: 'POINTS' | 'STAMPS' | null,
  purchase?: { points_delta: string | number; purchase_amount?: string | null },
) {
  if (
    kind === 'EARN' &&
    purchase?.purchase_amount &&
    String(purchase.points_delta) === '0' &&
    amountUnits(purchase.purchase_amount) > 0n
  )
    return 'owner.purchaseRecorded'
  if (unit === 'STAMPS' && kind === 'EARN') return 'owner.earnedStamps'
  if (unit === 'STAMPS' && kind === 'REDEEM') return 'owner.redeemedStamps'
  return `owner.transaction.${kind}`
}

export function loyaltyActionLabel(
  action: 'scan' | 'register' | 'earn' | 'redeem' | 'qr',
  unit?: 'POINTS' | 'STAMPS' | null,
) {
  if (unit === 'STAMPS' && action === 'earn') return 'owner.action.earnStamps'
  if (unit === 'STAMPS' && action === 'redeem') return 'owner.action.redeemStamps'
  return `owner.action.${action}`
}
