import { Navigate, type RouteObject } from 'react-router'
import { InitialRouteLoading, NotFound, RouteError } from './fallbacks'
import { portals, type Role } from '@/features/auth/contracts'
import { GuestOnly, PortalEntry, RequireAccess, SessionGate } from '@/features/auth/guards'

import { staffPermission } from '@/features/merchant-workspace/staff-access'

const roles: readonly Role[] = ['SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE']

export const routes: RouteObject[] = [
  {
    handle: 'publicWallet',
    ErrorBoundary: RouteError,
    HydrateFallback: InitialRouteLoading,
    children: [
      {
        path: 'rewards/:slug',
        lazy: () =>
          import('@/features/customer-wallet/page').then(({ WalletRewards }) => ({
            Component: WalletRewards,
          })),
      },
      {
        path: 'wallet',
        lazy: () =>
          import('@/features/customer-wallet/page').then(({ WalletLanding }) => ({
            Component: WalletLanding,
          })),
      },
      {
        path: 'recover',
        lazy: () =>
          import('@/features/customer-wallet/page').then(({ RecoverWallet }) => ({
            Component: RecoverWallet,
          })),
      },
      {
        path: 'enroll/:code',
        lazy: () =>
          import('@/features/customer-wallet/page').then(({ EnrollWallet }) => ({
            Component: EnrollWallet,
          })),
      },
    ],
  },
  {
    Component: SessionGate,
    ErrorBoundary: RouteError,
    HydrateFallback: InitialRouteLoading,
    children: [
      { index: true, Component: PortalEntry },
      {
        element: <GuestOnly />,
        children: [{ path: 'login', lazy: () => import('@/features/auth/login-page') }],
      },
      ...roles.map((role): RouteObject => ({
        path: portals[role],
        element: <RequireAccess roles={[role]} />,
        children: [
          {
            lazy: () => import('@/features/workspace/workspace-shell'),
            children: [
              {
                lazy: () =>
                  import('@/features/workspace/route-feedback').then(({ WorkspaceRouteError }) => ({
                    ErrorBoundary: WorkspaceRouteError,
                  })),
                children: [
                  ...(role === 'SUPER_ADMIN'
                    ? [
                        {
                          index: true,
                          handle: 'dashboard',
                          lazy: () => import('@/features/dashboard/page'),
                        } satisfies RouteObject,
                      ]
                    : role === 'MERCHANT_OWNER'
                      ? [
                          {
                            lazy: () => import('@/features/merchant-workspace/layout'),
                            children: [
                              {
                                index: true,
                                handle: 'dashboard',
                                lazy: () => import('@/features/merchant-workspace/dashboard'),
                              },
                              {
                                path: 'rewards',
                                handle: 'ownerRewards',
                                lazy: () => import('@/features/merchant-workspace/rewards-page'),
                              },
                              {
                                path: 'rewards/new',
                                handle: 'ownerRewards',
                                lazy: () => import('@/features/merchant-workspace/reward-editor'),
                              },
                              {
                                path: 'rewards/:rewardId',
                                handle: 'ownerRewards',
                                lazy: () => import('@/features/merchant-workspace/reward-editor'),
                              },
                              {
                                path: 'marketing',
                                handle: 'marketing',
                                lazy: () => import('@/features/marketing-owner/page'),
                              },
                              {
                                path: 'marketing/new',
                                handle: 'marketing',
                                lazy: () => import('@/features/marketing-owner/editor'),
                              },
                              {
                                path: 'marketing/:id',
                                handle: 'marketing',
                                lazy: () => import('@/features/marketing-owner/detail'),
                              },
                              {
                                path: 'marketing/:id/edit',
                                handle: 'marketing',
                                lazy: () => import('@/features/marketing-owner/editor'),
                              },
                              {
                                path: 'card',
                                handle: 'ownerCard',
                                lazy: () => import('@/features/merchant-workspace/card-page'),
                              },
                              {
                                path: 'branches',
                                handle: 'ownerBranches',
                                lazy: () => import('@/features/merchant-workspace/branches'),
                              },
                              {
                                path: 'branches/:branchId',
                                handle: 'ownerBranches',
                                lazy: () =>
                                  import('@/features/merchant-workspace/branches').then(
                                    ({ EditOwnerBranch }) => ({ Component: EditOwnerBranch }),
                                  ),
                              },
                              {
                                path: 'employees',
                                handle: 'ownerEmployees',
                                lazy: () => import('@/features/merchant-workspace/employees'),
                              },
                              {
                                path: 'employees/new',
                                handle: 'ownerEmployees',
                                lazy: () =>
                                  import('@/features/merchant-workspace/employee-editor').then(
                                    ({ CreateEmployee }) => ({ Component: CreateEmployee }),
                                  ),
                              },
                              {
                                path: 'employees/:employeeId',
                                handle: 'ownerEmployees',
                                lazy: () => import('@/features/merchant-workspace/employee-editor'),
                              },
                              {
                                path: 'subscription',
                                handle: 'ownerSubscription',
                                lazy: () => import('@/features/merchant-workspace/subscription'),
                              },
                              {
                                path: 'service',
                                handle: 'quickService',
                                lazy: () => import('@/features/merchant-workspace/quick-service'),
                              },
                              {
                                path: 'customers',
                                handle: 'ownerCustomers',
                                lazy: () => import('@/features/merchant-workspace/customers'),
                              },
                              {
                                path: 'customers/:customerId',
                                handle: 'ownerCustomers',
                                lazy: () =>
                                  import('@/features/merchant-workspace/customer-details'),
                              },
                              {
                                path: 'transactions',
                                handle: 'ownerTransactions',
                                lazy: () => import('@/features/merchant-workspace/transactions'),
                              },
                              {
                                path: 'loyalty',
                                handle: 'ownerLoyalty',
                                lazy: () =>
                                  import('@/features/merchant-workspace/loyalty-settings'),
                              },
                              {
                                path: 'analytics',
                                handle: 'ownerAnalytics',
                                lazy: () => import('@/features/merchant-workspace/analytics'),
                              },
                              {
                                path: 'settings',
                                handle: 'settings',
                                lazy: () => import('@/features/merchant-workspace/settings'),
                              },
                            ],
                          } satisfies RouteObject,
                        ]
                      : [
                          {
                            lazy: () => import('@/features/merchant-workspace/layout'),
                            children: [
                              {
                                index: true,
                                handle: 'home',
                                lazy: () =>
                                  import('@/features/merchant-workspace/employee-dashboard'),
                              },
                              {
                                path: 'settings',
                                handle: 'settings',
                                lazy: () => import('@/features/merchant-workspace/settings'),
                              },
                              {
                                element: (
                                  <RequireAccess
                                    anyPermission={[
                                      staffPermission.earn,
                                      staffPermission.redeem,
                                      staffPermission.register,
                                    ]}
                                  />
                                ),
                                children: [
                                  {
                                    path: 'service',
                                    handle: 'quickService',
                                    lazy: () =>
                                      import('@/features/merchant-workspace/quick-service'),
                                  },
                                ],
                              },
                              {
                                element: (
                                  <RequireAccess permissions={[staffPermission.customers]} />
                                ),
                                children: [
                                  {
                                    path: 'customers',
                                    handle: 'ownerCustomers',
                                    lazy: () => import('@/features/merchant-workspace/customers'),
                                  },
                                  {
                                    path: 'customers/:customerId',
                                    handle: 'ownerCustomers',
                                    lazy: () =>
                                      import('@/features/merchant-workspace/customer-details'),
                                  },
                                ],
                              },
                              {
                                element: (
                                  <RequireAccess permissions={[staffPermission.transactions]} />
                                ),
                                children: [
                                  {
                                    path: 'transactions',
                                    handle: 'ownerTransactions',
                                    lazy: () =>
                                      import('@/features/merchant-workspace/transactions'),
                                  },
                                ],
                              },
                              {
                                element: <RequireAccess permissions={[staffPermission.rewards]} />,
                                children: [
                                  {
                                    path: 'rewards',
                                    handle: 'ownerRewards',
                                    lazy: () =>
                                      import('@/features/merchant-workspace/rewards-page'),
                                  },
                                ],
                              },
                            ],
                          },
                        ]),
                  {
                    path: 'account',
                    children: [
                      {
                        index: true,
                        handle: 'account',
                        lazy: () =>
                          role !== 'SUPER_ADMIN'
                            ? import('@/features/merchant-workspace/settings').then(
                                ({ SettingsRedirect }) => ({ Component: SettingsRedirect }),
                              )
                            : import('@/features/auth/account-page'),
                      },
                      {
                        path: 'appearance',
                        handle: 'appearance',
                        lazy: () =>
                          role !== 'SUPER_ADMIN'
                            ? import('@/features/merchant-workspace/settings').then(
                                ({ SettingsRedirect }) => ({ Component: SettingsRedirect }),
                              )
                            : import('@/features/preferences/appearance-page'),
                      },
                    ],
                  },
                  ...(role === 'SUPER_ADMIN'
                    ? ([
                        {
                          path: 'merchants',
                          lazy: () => import('@/features/merchants/management-layout'),
                          children: [
                            {
                              index: true,
                              handle: 'merchants',
                              lazy: () =>
                                import('@/features/merchants/lists').then(({ MerchantList }) => ({
                                  Component: MerchantList,
                                })),
                            },
                            {
                              path: 'new',
                              handle: 'merchants',
                              lazy: () => import('@/features/merchants/wizard-page'),
                            },
                            {
                              path: ':merchantId',
                              lazy: () =>
                                import('@/features/merchants/detail-page').then(
                                  ({ MerchantDetail }) => ({ Component: MerchantDetail }),
                                ),
                              children: [
                                {
                                  index: true,
                                  handle: 'merchants',
                                  lazy: () =>
                                    import('@/features/merchants/detail-page').then(
                                      ({ MerchantOverview }) => ({ Component: MerchantOverview }),
                                    ),
                                },
                                {
                                  path: 'edit',
                                  handle: 'merchants',
                                  lazy: () =>
                                    import('@/features/merchants/edit-pages').then(
                                      ({ EditMerchant }) => ({ Component: EditMerchant }),
                                    ),
                                },
                                {
                                  path: 'branches',
                                  handle: 'merchants',
                                  lazy: () =>
                                    import('@/features/merchants/lists').then(
                                      ({ MerchantBranches }) => ({ Component: MerchantBranches }),
                                    ),
                                },
                                {
                                  path: 'branches/new',
                                  handle: 'merchants',
                                  lazy: () =>
                                    import('@/features/merchants/edit-pages').then(
                                      ({ EditBranch }) => ({ Component: EditBranch }),
                                    ),
                                },
                                {
                                  path: 'branches/:branchId/edit',
                                  handle: 'merchants',
                                  lazy: () =>
                                    import('@/features/merchants/edit-pages').then(
                                      ({ EditBranch }) => ({ Component: EditBranch }),
                                    ),
                                },
                                {
                                  path: 'owner',
                                  handle: 'merchants',
                                  lazy: () => import('@/features/merchants/owner-page'),
                                },
                                {
                                  path: 'subscription',
                                  lazy: () => import('@/features/subscriptions/layout'),
                                  children: [
                                    {
                                      lazy: () =>
                                        import('@/features/subscriptions/layout').then(
                                          ({ MerchantSubscriptionTabs }) => ({
                                            Component: MerchantSubscriptionTabs,
                                          }),
                                        ),
                                      children: [
                                        {
                                          index: true,
                                          handle: 'subscriptions',
                                          lazy: () =>
                                            import('@/features/subscriptions/merchant-page').then(
                                              ({ MerchantSubscription }) => ({
                                                Component: MerchantSubscription,
                                              }),
                                            ),
                                        },
                                        {
                                          path: 'branches/:branchId',
                                          handle: 'subscriptions',
                                          lazy: () =>
                                            import('@/features/subscriptions/branch-page'),
                                        },
                                        {
                                          path: 'branches/:branchId/history',
                                          handle: 'subscriptions',
                                          lazy: () =>
                                            import('@/features/subscriptions/merchant-page').then(
                                              ({ SubscriptionHistory }) => ({
                                                Component: SubscriptionHistory,
                                              }),
                                            ),
                                        },
                                        {
                                          path: 'branches/:branchId/payments',
                                          handle: 'subscriptions',
                                          lazy: () =>
                                            import('@/features/subscriptions/payments-page').then(
                                              ({ MerchantPayments }) => ({
                                                Component: MerchantPayments,
                                              }),
                                            ),
                                        },
                                        {
                                          path: 'history',
                                          handle: 'subscriptions',
                                          lazy: () =>
                                            import('@/features/subscriptions/merchant-page').then(
                                              ({ SubscriptionHistory }) => ({
                                                Component: SubscriptionHistory,
                                              }),
                                            ),
                                        },
                                        {
                                          path: 'payments',
                                          handle: 'payments',
                                          lazy: () =>
                                            import('@/features/subscriptions/payments-page').then(
                                              ({ MerchantPayments }) => ({
                                                Component: MerchantPayments,
                                              }),
                                            ),
                                        },
                                      ],
                                    },
                                  ],
                                },
                              ],
                            },
                          ],
                        },
                        {
                          lazy: () => import('@/features/subscriptions/layout'),
                          children: [
                            {
                              path: 'subscriptions',
                              handle: 'subscriptions',
                              lazy: () => import('@/features/subscriptions/subscription-list'),
                            },
                            {
                              path: 'settings/pricing',
                              handle: 'pricing',
                              lazy: () => import('@/features/subscriptions/pricing-page'),
                            },
                            {
                              path: 'subscriptions/pricing',
                              element: <Navigate replace to="/admin/settings/pricing" />,
                            },
                            {
                              path: 'wallet',
                              handle: 'wallet',
                              lazy: () => import('@/features/wallet-admin/page'),
                            },
                            {
                              path: 'marketing',
                              handle: 'marketing',
                              lazy: () => import('@/features/marketing-admin/page'),
                            },
                            {
                              path: 'payments',
                              handle: 'payments',
                              lazy: () => import('@/features/subscriptions/payments-page'),
                            },
                          ],
                        },
                        {
                          path: 'settings',
                          handle: 'settings',
                          lazy: () => import('@/features/workspace/settings-page'),
                        },
                        {
                          path: 'settings/appearance',
                          handle: 'appearance',
                          lazy: () => import('@/features/preferences/appearance-page'),
                        },
                      ] satisfies RouteObject[])
                    : []),
                  { path: '*', lazy: () => import('@/features/workspace/route-feedback') },
                ],
              },
            ],
          },
        ],
      })),
      { path: '*', Component: NotFound },
    ],
  },
]
