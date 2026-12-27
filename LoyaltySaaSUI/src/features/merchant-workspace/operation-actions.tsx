import { Coins, Gift, QrCode, ScanLine, UserRoundPlus } from 'lucide-react'
import { lazy, Suspense, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AsyncContent } from '@/components/shared/async-content'
import { useIdentity } from '@/features/auth/context'
import { staffCan } from './staff-access'
import { Button } from '@/components/ui/button'
import { branchOperational, useBranchSubscription, useOwnerBranch, type Schema } from './api'

const Operations = lazy(() => import('./operations'))
const RegistrationQr = lazy(() => import('./registration-qr'))
const icons = { scan: ScanLine, register: UserRoundPlus, earn: Coins, redeem: Gift, qr: QrCode }
type Action = keyof typeof icons
const allActions: Action[] = ['scan', 'register', 'earn', 'redeem', 'qr']

export function ContextActions({
  actions,
  customer,
  rewardId,
}: {
  actions?: readonly Action[]
  customer?: Schema['CustomerIdentity']
  rewardId?: string
}) {
  const identity = useIdentity()
  const { branchId, invalid } = useOwnerBranch()
  const coverage = useBranchSubscription(branchId)
  return (
    <OperationActions
      key={branchId ?? 'all'}
      branchId={branchId}
      operational={
        !invalid &&
        Boolean(
          branchId &&
          (identity.role === 'EMPLOYEE' || (coverage.data && branchOperational(coverage.data))),
        )
      }
      actions={actions}
      customer={customer}
      rewardId={rewardId}
    />
  )
}

export function OperationActions({
  actions = allActions,
  branchId,
  operational,
  customer,
  rewardId,
}: {
  actions?: readonly Action[]
  branchId?: string
  operational: boolean
  customer?: Schema['CustomerIdentity']
  rewardId?: string
}) {
  const { t } = useTranslation()
  const identity = useIdentity()
  const allowed = actions.filter((item) =>
    item === 'scan'
      ? staffCan(identity, 'earn') || staffCan(identity, 'redeem')
      : staffCan(identity, item === 'qr' ? 'register' : item),
  )
  const [action, setAction] = useState<Action>()
  const close = () => setAction(undefined)
  if (!allowed.length) return null
  return (
    <div className="grid gap-2">
      {!operational && (
        <p className="text-sm text-muted-foreground" role="status">
          {t(branchId ? 'owner.branchOperationsUnavailable' : 'owner.chooseBranchForActions')}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {allowed.map((item) => {
          const Icon = icons[item]
          return (
            <Button
              key={item}
              variant="outline"
              disabled={!operational}
              onClick={() => setAction(item)}
            >
              <Icon className="size-4" aria-hidden="true" />
              {t(`owner.action.${item}`)}
            </Button>
          )
        })}
      </div>
      {branchId && operational && action && allowed.includes(action) && (
        <Suspense fallback={<AsyncContent state="loading" />}>
          {action === 'qr' ? (
            <RegistrationQr branchId={branchId} close={close} />
          ) : (
            <Operations
              action={action}
              branchId={branchId}
              close={close}
              initialCustomer={customer}
              rewardId={rewardId}
            />
          )}
        </Suspense>
      )}
    </div>
  )
}
