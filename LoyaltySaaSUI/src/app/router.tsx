import type { RouteObject } from 'react-router'
import { InitialRouteLoading, NotFound, RouteError } from './fallbacks'
import { portals, type Role } from '@/features/auth/contracts'
import { GuestOnly, PortalEntry, RequireAccess, SessionGate } from '@/features/auth/guards'

const roles: readonly Role[] = ['SUPER_ADMIN', 'MERCHANT_OWNER', 'EMPLOYEE']

export const routes: RouteObject[] = [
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
                  {
                    index: true,
                    handle: 'home',
                    lazy: () => import('@/features/auth/portal-page'),
                  },
                  {
                    path: 'account',
                    children: [
                      {
                        index: true,
                        handle: 'account',
                        lazy: () => import('@/features/auth/account-page'),
                      },
                      {
                        path: 'appearance',
                        handle: 'appearance',
                        lazy: () => import('@/features/preferences/appearance-page'),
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
                              path: 'subscriptions/pricing',
                              handle: 'pricing',
                              lazy: () => import('@/features/subscriptions/pricing-page'),
                            },
                            {
                              path: 'payments',
                              handle: 'payments',
                              lazy: () => import('@/features/subscriptions/payments-page'),
                            },
                          ],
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
