# API authorization matrix

Application paths in the table are relative to `/api/v1`. Health and Apple Wallet Web Service paths are absolute. Role names refer to a live access-cookie session. State and ownership checks apply in the backend before list filters, counts and response serialization.

- **Admin** means an expressly permitted Super Admin operation. Merchant-nested resources must belong to the named merchant. Support reads can include inactive resources and use the existing audit rules.
- **Owner** means the authenticated merchant only. Operational changes require current coverage. Historical reads remain available after expiry. Branch-specific changes also check the relevant branch and coverage.
- **Employee** always requires an active account, merchant and assigned branch plus subscription coverage for that branch. The listed grant applies to the employee. Owners need no employee grant. Merchant-wide customer access excludes other branches' restricted ledger details and allocation breakdowns.
- **Own identity/session** means the server-derived identity or session. Logout is idempotent. Cookie-authenticated writes and public enrollment, recovery and issuance writes require the configured trusted origin. Apple Wallet protocol operations use their existing provider-specific authorization.
- The response column names the OpenAPI response model or media. Customer detail only contains loyalty history or a loyalty code when the caller has the grants applicable to those fields. Employee dashboard fields are limited by the grants in the identity contract. No model includes passwords, Wallet authentication tokens, push tokens or provider credentials. Recovery links and save links are intentionally sensitive outputs for their approved flows.
- Arabic and English fields follow the same role, tenant, branch, coverage, and response rules as their corresponding business fields. Merchant owners alone can patch branch proximity text. Public enrollment exposes only the names resolved from an active, covered link. Public rewards expose catalog text for active rewards of the active merchant. Bilingual search, sorting, and counts operate within the authorized scope. The body fields and validation limits are listed in the [frontend API handoff](../../README.md#arabic-and-english-business-content).

| Method and path | Authentication or role | Employee grant | Object scope | Eligibility | Response |
|---|---|---|---|---|---|
| `GET /health/live` | Public | — | Public response | Public policy | `dict` |
| `GET /health/ready` | Public | — | Public response | Public policy | `dict` |
| `GET /merchant-owners` | Admin | — | Platform / scoped IDs | Live administrator | `PaginatedResponse[UserResponse]` |
| `GET /merchant-owners/{user_id}` | Admin | — | Platform / scoped IDs | Live administrator | `UserResponse` |
| `PATCH /merchant-owners/{user_id}` | Admin | — | Platform / scoped IDs | Live administrator | `UserResponse` |
| `PUT /merchant-owners/{user_id}/status` | Admin | — | Platform / scoped IDs | Live administrator | `UserResponse` |
| `PUT /merchant-owners/{user_id}/password` | Admin | — | Platform / scoped IDs | Live administrator | `Status and headers` |
| `POST /auth/login` | Credentials | — | Own identity/session | Flow eligibility | `IdentityResponse` |
| `POST /auth/refresh` | Refresh cookie | — | Own identity/session | Flow eligibility | `IdentityResponse` |
| `POST /auth/logout` | Optional session cookie | — | Own identity/session | Flow eligibility | `Status and headers` |
| `POST /auth/logout-all` | Any signed-in role | — | Own identity/session | Live session | `Status and headers` |
| `PUT /auth/password` | Any signed-in role | — | Own identity/session | Live session | `Status and headers` |
| `GET /auth/me` | Any signed-in role | — | Own identity/session | Live session | `IdentityResponse` |
| `PATCH /auth/me` | Any signed-in role | — | Own identity | Live session, current password, current merchant and branch coverage where applicable | `IdentityResponse` |
| `POST /auth/me/email-verification` | Any signed-in role | — | New email for own identity and current session | Live account and scope, coverage and send limits | `EmailChangeSent` |
| `POST /auth/me/email-verification/verify` | Any signed-in role | — | Exact pending destination and current session | Live account and scope, coverage, attempts and expiry | `EmailChangeVerified` |
| `DELETE /auth/me/email-verification` | Any signed-in role | — | Exact challenge for own identity and current session | Live account, scope and coverage | `Status and headers` |
| `GET /translation-assistance` | Admin | — | Provider availability | Live administrator | `TranslationAvailability` |
| `POST /translation-assistance` | Admin | — | Approved public merchant and branch fields | Live administrator, enabled provider and Redis quota | `TranslationResult` |
| `POST /merchants` | Admin | — | Platform / scoped IDs | Live administrator | `MerchantCreated` |
| `GET /merchants` | Admin | — | Platform / scoped IDs | Live administrator | `PaginatedResponse[MerchantResponse]` |
| `GET /merchants/{merchant_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `MerchantResponse` |
| `GET /merchants/{merchant_id}/owner` | Admin | — | Owner assigned to the named merchant | Live administrator | `UserResponse` |
| `PATCH /merchants/{merchant_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `MerchantResponse` |
| `PUT /merchants/{merchant_id}/status` | Admin | — | Named merchant / nested IDs | Live administrator | `MerchantResponse` |
| `GET /merchants/{merchant_id}/logo` | Admin | — | Named merchant / nested IDs | Live administrator | `PNG` |
| `PUT /merchants/{merchant_id}/logo` | Admin | — | Named merchant / nested IDs | Live administrator | `MerchantResponse` |
| `GET /my/merchant` | Owner | — | Own merchant | Live owner / authorized history | `MerchantResponse` |
| `PATCH /my/merchant` | Owner | — | Own merchant | Live owner / operational coverage | `MerchantResponse` |
| `GET /my/merchant/logo` | Owner | — | Own merchant | Live owner / authorized history | `PNG` |
| `GET /my/merchant/branding/logo` | Employee | — | Assigned merchant | Live employee, active branch, and current branch coverage | `PNG` |
| `GET /my/merchant/branding` | Employee | — | Assigned merchant and branch | Live employee, active branch, and current branch coverage | `EmployeeWorkspaceNames` |
| `PUT /my/merchant/logo` | Owner | — | Own merchant | Live owner / operational coverage | `MerchantResponse` |
| `GET /merchants/{merchant_id}/branches` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[BranchResponse]` |
| `POST /merchants/{merchant_id}/branches` | Admin | — | Named merchant / nested IDs | Live administrator | `BranchResponse` |
| `GET /merchants/{merchant_id}/branches/{branch_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `BranchResponse` |
| `PATCH /merchants/{merchant_id}/branches/{branch_id}` | Admin | — | Named merchant / nested IDs | Live administrator. Coordinates may be edited. Proximity settings remain owner-only. | `BranchResponse` |
| `PUT /merchants/{merchant_id}/branches/{branch_id}/status` | Admin | — | Named merchant / nested IDs | Live administrator | `BranchResponse` |
| `GET /my/branches` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[BranchResponse]` |
| `GET /my/branches/{branch_id}` | Owner / Employee | `branch.read` | Own merchant / employee branch | Live account / employee coverage | `BranchResponse` |
| `PATCH /my/branches/{branch_id}` | Owner | — | Own merchant | Live owner / operational coverage | `BranchResponse` |
| `GET /my/employees` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[UserResponse]` |
| `POST /my/employees` | Owner | — | Own merchant | Live owner / operational coverage | `UserResponse` |
| `GET /my/employees/assignable-permissions` | Owner | — | Own merchant | Live owner / authorized history | `list` |
| `GET /my/employees/{user_id}` | Owner | — | Own merchant | Live owner / authorized history | `IdentityResponse` |
| `PATCH /my/employees/{user_id}` | Owner | — | Own merchant | Live owner / operational coverage | `UserResponse` |
| `PUT /my/employees/{user_id}/branch` | Owner | — | Own merchant | Live owner / operational coverage | `UserResponse` |
| `PUT /my/employees/{user_id}/permissions` | Owner | — | Own merchant | Live owner / operational coverage | `IdentityResponse` |
| `PUT /my/employees/{user_id}/password` | Owner | — | Own merchant | Live owner / operational coverage | `Status and headers` |
| `PUT /my/employees/{user_id}/status` | Owner | — | Own merchant | Live owner / operational coverage | `UserResponse` |
| `GET /my/customers` | Owner / Employee | `customers.view` | Own merchant | Live account / employee coverage. Both roles may read the displayed balance. Only the owner can sort by total points balance. | `PaginatedResponse[CustomerListRow]` |
| `GET /my/customers/{customer_id}` | Owner / Employee | `customers.view` | Own merchant | Live account / employee coverage. Birth date is staff-only. Use `include_proximity=true` to request the saved proximity preference and Apple job status. | `CustomerDetail` |
| `POST /my/customers` | Owner / Employee | `customers.create` | Own merchant / employee branch | Live account / employee coverage | `CustomerResponse` |
| `PATCH /my/customers/{customer_id}` | Owner / Employee | `customers.update` | Own merchant | Live account / employee coverage | `CustomerResponse` |
| `PUT /my/customers/{customer_id}/proximity` | Owner / Employee | `customers.update` | Own merchant | Trusted origin, live account, branch and subscription checks, per-actor rate limit | `CustomerProximity` |
| `PUT /my/customers/{customer_id}/status` | Owner / Employee | `customers.change_status` | Own merchant | Live account / employee coverage | `CustomerResponse` |
| `POST /my/customers/{customer_id}/recovery-links` | Owner / Employee | `customers.recover` | Own merchant | Live account / employee coverage | `RecoveryLink` |
| `GET /merchants/{merchant_id}/customers` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[CustomerListRow]` |
| `GET /merchants/{merchant_id}/customers/count` | Admin | — | Named merchant / nested IDs | Live administrator | `CustomerCount` |
| `GET /merchants/{merchant_id}/customers/{customer_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `SupportCustomerDetail` |
| `GET /my/branches/{branch_id}/registration` | Owner / Employee | `customers.create` | Own merchant / employee branch | Live account / employee coverage | `RegistrationLink` |
| `GET /public/customers/enroll/{code}` | Public | — | Active registration branch + coverage | Public policy | `EnrollmentPage` |
| `GET /public/customers/enroll/{code}/logo` | Public | — | Active registration branch + coverage | Public policy | `PNG` |
| `POST /public/customers/enroll/{code}` | Public | — | Active registration branch + coverage | Public policy | `EnrollmentAccepted` |
| `POST /public/customers/recovery/consume` | One-time recovery token | — | Token customer + eligibility | Flow eligibility | `Status and headers` |
| `GET /public/customers/wallet-session` | Customer proof | — | Proof customer and merchant | Live account, branch and coverage | `CustomerWalletSession` |
| `DELETE /public/customers/wallet-session/promotional-consent` | Customer proof | — | Proof customer and merchant | Live account, trusted origin and rate limit | `204` |
| `GET /my/loyalty/settings` | Owner | — | Own merchant | Live owner / authorized history | `SettingsResponse` |
| `PATCH /my/loyalty/settings` | Owner | — | Own merchant | Live owner / operational coverage | `SettingsResponse` |
| `POST /my/loyalty/settings/program` | Owner | — | Own merchant | Operational coverage, matching settings version, all balances zero | `SettingsResponse` |
| `GET /my/loyalty/products` | Owner / Employee | `loyalty.earn` | Own merchant, assigned branch for employees | Live account, employee coverage, covered branch for earning | `PaginatedResponse[ProductResponse]` |
| `POST /my/loyalty/products`, `PUT /my/loyalty/products/{product_id}` | Owner | — | Own merchant | Operational coverage, active stamp program | `ProductResponse` |
| `POST /my/loyalty/customer-lookup` | Owner / Employee | `loyalty.earn` | Own merchant | Live account / employee coverage | `CustomerIdentity` |
| `POST /my/loyalty/earn/preview` | Owner / Employee | `loyalty.earn` | Own merchant / employee branch | Live account / employee coverage | `PreviewResponse` |
| `POST /my/loyalty/transactions` | Owner / Employee | `loyalty.earn` | Own merchant / employee branch | Live account / employee coverage | `TransactionResponse` |
| `GET /my/loyalty/transactions` | Owner / Employee | `loyalty.transactions.view` | Own merchant / employee branch | Live account / employee coverage. Customer-name filtering respects transaction scope. Staff-name filtering and full labels are owner-only. | `TransactionsPage` |
| `GET /my/loyalty/transactions/{transaction_id}` | Owner / Employee | `loyalty.transactions.view` | Own merchant / employee branch | Live account / employee coverage | `TransactionResponse` |
| `POST /my/loyalty/transactions/{transaction_id}/reversals` | Owner / Employee | `loyalty.reverse` | Own merchant / employee branch | Live account / employee coverage | `TransactionResponse` |
| `GET /merchants/{merchant_id}/loyalty/settings` | Admin | — | Named merchant / nested IDs | Live administrator | `SettingsResponse` |
| `GET /merchants/{merchant_id}/loyalty/statistics` | Admin | — | Named merchant / nested IDs | Live administrator | `LoyaltyStatistics` |
| `GET /merchants/{merchant_id}/loyalty/transactions` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[TransactionResponse]` |
| `GET /merchants/{merchant_id}/loyalty/transactions/{transaction_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `TransactionResponse` |
| `GET /my/rewards` | Owner / Employee | `rewards.view` | Own merchant | Live account / employee coverage | `PaginatedResponse[RewardResponse]` |
| `POST /my/rewards` | Owner | — | Own merchant | Live owner / operational coverage | `RewardResponse` |
| `POST /my/rewards/customer-lookup` | Owner / Employee | `rewards.redeem` | Own merchant | Live account / employee coverage | `PaginatedResponse[CustomerIdentity]` |
| `POST /my/rewards/redemptions/preview` | Owner / Employee | `rewards.redeem` | Own merchant / employee branch | Live account / employee coverage | `RedemptionPreview` |
| `POST /my/rewards/redemptions` | Owner / Employee | `rewards.redeem` | Own merchant / employee branch | Live account / employee coverage | `TransactionResponse` |
| `GET /my/rewards/active` | Owner | — | Own merchant | Live owner / authorized history | `RewardResponse or null` |
| `GET /my/rewards/{reward_id}` | Owner / Employee | `rewards.view` | Own merchant | Live account / employee coverage | `RewardResponse` |
| `PATCH /my/rewards/{reward_id}` | Owner | — | Own merchant | Live owner / operational coverage | `RewardResponse` |
| `DELETE /my/rewards/{reward_id}` | Owner | — | Own merchant | Live owner / operational coverage | `Status and headers` |
| `PUT /my/rewards/{reward_id}/image` | Owner | — | Own merchant | Live owner / operational coverage | `RewardResponse` |
| `DELETE /my/rewards/{reward_id}/image` | Owner | — | Own merchant | Live owner / operational coverage | `PNG` |
| `GET /my/rewards/{reward_id}/image` | Owner / Employee | `rewards.view` | Own merchant | Live account / employee coverage | `PNG` |
| `GET /merchants/{merchant_id}/rewards` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[RewardResponse]` |
| `GET /merchants/{merchant_id}/rewards/{reward_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `RewardResponse` |
| `GET /merchants/{merchant_id}/rewards/{reward_id}/image` | Admin | — | Named merchant / nested IDs | Live administrator | `PNG` |
| `GET /my/merchant/proximity` | Owner | — | Own merchant | Live owner / authorized history | `ProximityStatus` |
| `GET /merchants/{merchant_id}/proximity` | Admin | — | Named merchant / nested IDs | Live administrator | `ProximityStatus` |
| `GET /my/merchant/card-design` | Owner | — | Own merchant | Live owner / authorized history | `DesignResponse` |
| `PATCH /my/merchant/card-design` | Owner | — | Own merchant | Live owner / operational coverage | `DesignResponse` |
| `GET /my/merchant/card-design/strip-image` | Owner | — | Own merchant | Live owner / authorized history | `PNG` |
| `PUT /my/merchant/card-design/strip-image` | Owner | — | Own merchant | Live owner / operational coverage | `DesignResponse` |
| `DELETE /my/merchant/card-design/strip-image` | Owner | — | Own merchant | Live owner / operational coverage | `Status and headers` |
| `GET /merchants/{merchant_id}/card-design` | Admin | — | Named merchant / nested IDs | Live administrator | `DesignResponse` |
| `GET /merchants/{merchant_id}/card-design/strip-image` | Admin | — | Named merchant / nested IDs | Live administrator | `PNG` |
| `GET /my/branches/{branch_id}/card-design` | Owner | — | Own branch | Active merchant, live owner | `BranchDesignResponse` |
| `PUT /my/branches/{branch_id}/card-design` | Owner | — | Own branch | Active branch and current branch coverage | `BranchDesignResponse` |
| `GET /my/branches/{branch_id}/card-design/images/{kind}` | Owner | — | Own branch | Active merchant, live owner | `PNG` |
| `GET /my/wallet/summary`, `GET /my/wallet/records` | Owner | — | Own merchant / optional branch | Active merchant, live owner | Scoped summary or paginated records |
| `GET /my/wallet/google/jobs` | Owner | — | Own merchant / optional branch | Active merchant, live owner | `PaginatedResponse[MerchantGoogleJob]` |
| `POST /my/wallet/google/jobs/{job_id}/retry` | Owner | — | Own job in the named branch | Active covered branch, eligible latest failed job, trusted origin and rate limit | `204` |
| `GET /public/customers/wallet-session/rewards` | Customer proof | — | Proof customer and merchant | Active customer, merchant and covered registration branch | `CustomerRewards` |
| `GET /public/customers/wallet-session/design/{kind}` | Customer proof | — | Proof customer's registration branch | Active customer, merchant and covered registration branch | `PNG` |
| `GET /my/customers/{customer_id}/wallet` | Owner / Employee | `customers.view` | Own merchant | Live account / employee coverage | `WalletStatus` |
| `GET /merchants/{merchant_id}/customers/{customer_id}/wallet` | Admin | — | Named merchant / nested IDs | Live administrator | `WalletStatus` |
| `POST /public/customers/apple-wallet/{slug}` | Customer proof | — | Customer + merchant proof + coverage | Flow eligibility | `Signed pass / protocol status` |
| `GET /public/wallet/capabilities` | Public | — | Public response | Public policy | `WalletCapabilities` |
| `POST /public/customers/google-wallet/{slug}` | Customer proof | — | Customer + merchant proof + coverage | Flow eligibility | `GoogleSaveResponse` |
| `GET /public/merchants/{slug}/wallet-assets/{kind}/{version}` | Public | — | Named public merchant asset | Public policy | `PNG` |
| `GET /public/merchants/{slug}/program` | Public | — | Named active merchant, active covered branches | Public rate limit | `PublicProgram` |
| `GET /public/merchants/{slug}/program/logo` | Public | — | Named active merchant branding | Public rate limit | `PNG` |
| `GET /public/merchants/{slug}/rewards` | Public | — | Named public merchant asset | Public policy | `PaginatedResponse[PublicReward]` |
| `GET /public/merchants/{slug}/rewards/images/{image_key}` | Public | — | Named public merchant asset | Public policy | `PNG` |
| `GET /my/marketing/birthday` | Owner | — | Own merchant | Live owner / authorized settings read | `BirthdaySettings or null` |
| `PUT /my/marketing/birthday` | Owner | — | Own merchant | Live owner / operational coverage / CSRF / rate limit | `BirthdaySettings` |
| `GET /my/marketing/reactivation` | Owner | — | Own merchant | Live owner / authorized settings read | `ReactivationScheduleView or null` |
| `PUT /my/marketing/reactivation` | Owner | — | Own merchant | Live owner / operational coverage / trusted origin / rate limit | `ReactivationScheduleView` |
| `PUT /my/marketing/reward-alerts` | Owner | — | Own merchant | Live owner / operational coverage / trusted origin / rate limit | `RewardAlertSettings` |
| `GET /my/marketing/notifications` | Owner | — | Own merchant and optional owned branch | Live owner / authorized history | `PaginatedResponse[NotificationRow]` |
| `POST /my/marketing/audience/preview` | Owner | — | Own merchant and eligible audience | Live owner / operational coverage / trusted origin / rate limit | `AudiencePreview` |
| `GET /my/marketing/campaigns/{campaign_id}/events` | Owner | — | Own merchant and named campaign | Live owner / authorized history | `PaginatedResponse[CampaignEvent]` |
| `GET /my/marketing/policy` | Owner | — | Own merchant | Live owner / authorized history | `MarketingPolicy` |
| `GET /my/marketing/campaigns` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[CampaignView]` |
| `POST /my/marketing/campaigns` | Owner | — | Own merchant | Live owner / operational coverage | `CampaignDetail` |
| `GET /my/marketing/campaigns/{campaign_id}` | Owner | — | Own merchant | Live owner / authorized history | `CampaignDetail` |
| `PUT /my/marketing/campaigns/{campaign_id}` | Owner | — | Own merchant | Live owner / operational coverage | `CampaignDetail` |
| `GET /my/marketing/campaigns/{campaign_id}/preview` | Owner | — | Own merchant | Live owner / operational coverage | `AudiencePreview` |
| `POST /my/marketing/campaigns/{campaign_id}/submit` | Owner | — | Own merchant | Live owner / operational coverage | `CampaignView` |
| `POST /my/marketing/campaigns/{campaign_id}/cancel` | Owner | — | Own merchant | Live owner / operational coverage | `CampaignView` |
| `GET /my/marketing/campaigns/{campaign_id}/recipients` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[RecipientView]` |
| `GET /merchants/{merchant_id}/marketing/policy` | Admin | — | Named merchant / nested IDs | Live administrator | `MarketingPolicy` |
| `PATCH /merchants/{merchant_id}/marketing/policy` | Admin | — | Named merchant / nested IDs | Live administrator | `MarketingPolicy` |
| `GET /merchants/{merchant_id}/marketing/campaigns` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[CampaignView]` |
| `GET /merchants/{merchant_id}/marketing/campaigns/{campaign_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `CampaignDetail` |
| `GET /merchants/{merchant_id}/marketing/campaigns/{campaign_id}/recipients` | Admin | — | Named merchant / nested IDs | Live administrator | `PaginatedResponse[RecipientView]` |
| `GET /subscriptions/settings` | Admin | — | Platform / scoped IDs | Live administrator | `SettingsView` |
| `PATCH /subscriptions/settings` | Admin | — | Platform / scoped IDs | Live administrator | `SettingsView` |
| `POST /subscriptions/price-preview` | Admin | — | Platform / scoped IDs | Live administrator | `QuoteView` |
| `GET /subscriptions/merchants` | Admin | — | Platform / scoped IDs | Live administrator | `PaginatedResponse[MerchantSubscriptionRow]` |
| `GET /subscriptions/summary` | Admin | — | Platform | Live administrator | `SubscriptionWorkspaceSummary` |
| `GET /subscriptions/periods` | Admin | — | Platform / scoped IDs | Live administrator | `PaginatedResponse[PeriodView]` |
| `GET /subscriptions/payments` | Admin | — | Platform / scoped IDs | Live administrator | `PaginatedResponse[PlatformPaymentView]` |
| `GET /subscriptions/payments/summary` | Admin | — | Filtered platform subscription payments | Live administrator | `PaymentSummary` |
| `GET /subscriptions/payments/{payment_id}` | Admin | — | Platform / scoped IDs | Live administrator | `PaymentView` |
| `GET /subscriptions/payments/{payment_id}/receipt` | Admin | — | Exact immutable payment | Live administrator, download limit | A4 PDF |
| `GET /subscriptions/analytics` | Admin | — | Platform / scoped IDs | Live administrator | `SubscriptionAnalytics` |
| `GET /merchants/{merchant_id}/subscription` | Admin | — | Named merchant / nested IDs | Live administrator | `SubscriptionView` |
| `GET /merchants/{merchant_id}/subscription/periods/{period_id}` | Admin | — | Named merchant / nested IDs | Live administrator | `PeriodDetail` |
| `GET /merchants/{merchant_id}/subscription/workspace` | Admin | — | Named merchant | Live administrator | `SubscriptionWorkspace` |
| `GET /merchants/{merchant_id}/subscription/branches` | Admin | — | Named merchant and optional period | Live administrator | `PaginatedResponse[CoverageBranch]` |
| `POST /merchants/{merchant_id}/subscription/trial/preview` | Admin | — | Named merchant / selected branches | Live administrator and trial eligibility | `TrialPreview` |
| `POST /merchants/{merchant_id}/subscription/trial` | Admin | — | Named merchant / nested IDs | Live administrator | `PeriodView` |
| `POST /merchants/{merchant_id}/subscription/trial/extension/preview` | Admin | — | Named merchant / active trial | Live administrator and non-overlap | `TrialPreview` |
| `POST /merchants/{merchant_id}/subscription/trial/extension` | Admin | — | Named merchant / nested IDs | Live administrator | `PeriodView` |
| `POST /merchants/{merchant_id}/subscription/periods/{period_id}/upgrade` and `POST /merchants/{merchant_id}/subscription/periods/{period_id}/upgrade/preview` | Admin | — | Named merchant | Live administrator and trusted origin. Deprecated endpoints return 410. | `ErrorBody` |
| `POST /merchants/{merchant_id}/subscription/purchase/preview` | Admin | — | Named merchant / nested IDs | Live administrator | `QuoteView` |
| `POST /merchants/{merchant_id}/subscription/purchase` | Admin | — | Named merchant / nested IDs | Live administrator | `ConfirmedPurchase` |
| `POST /merchants/{merchant_id}/subscription/purchase/batch` and `POST /merchants/{merchant_id}/subscription/purchase/batch/preview` | Admin | — | Selected branches from named merchant | Live administrator and atomic confirmation | `BatchPreview` or `ConfirmedBatch` |
| `GET /subscriptions/branches`, `GET /subscriptions/branches/summary` and `GET /merchants/{merchant_id}/subscription/branches/{branch_id}` | Admin | — | Platform or named branch | Live administrator | Branch summaries and current coverage |
| `GET /subscriptions/batches/{batch_id}` and `GET /subscriptions/batches/{batch_id}/receipt` | Admin | — | Immutable payment group | Live administrator | Allocations or private PDF |
| `GET /admin/wallet/summary`, `GET /admin/wallet/records`, `GET /admin/wallet/jobs` and `POST /admin/wallet/jobs/{job_id}/retry` | Admin | — | Platform list scope and named job | Live administrator, trusted origin and bounded eligible retry | Sanitized update evidence |
| `GET /admin/marketing/summary`, `GET /admin/marketing/campaigns`, `GET /admin/marketing/proximity` and `GET /admin/marketing/campaigns/{campaign_id}` | Admin | — | Platform list scope and named campaign | Live administrator | Campaign and proximity monitoring |
| `GET /my/subscription` | Owner | — | Own merchant | Live owner / authorized history | `SubscriptionView` |
| `GET /my/subscription/branches` | Owner | — | Own merchant; optional owned branch | Live owner / authorized history | `PaginatedResponse[OwnerBranchSubscription]` |
| `GET /my/subscription/periods` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[PeriodView]` |
| `GET /my/subscription/periods/{period_id}` | Owner | — | Own merchant | Live owner / authorized history | `PeriodDetail` |
| `GET /my/subscription/payments` | Owner | — | Own merchant | Live owner / authorized history | `PaginatedResponse[PaymentView]` |
| `GET /my/subscription/payments/{payment_id}` | Owner | — | Own merchant | Live owner / authorized history | `PaymentView` |
| `GET /analytics/admin/dashboard/finance`, `GET /analytics/admin/dashboard/coverage`, `GET /analytics/admin/dashboard/usage` | Admin | — | Platform | Live administrator. Finance reads are audited. | `DashboardFinance`, `DashboardCoverage`, `DashboardUsage` |
| `GET /analytics/admin/overview` | Admin | — | Platform / scoped IDs | Live administrator | `AdminOverview` |
| `GET /analytics/admin/merchants` | Admin | — | Platform / scoped IDs | Live administrator | `AdminMerchants` |
| `GET /analytics/admin/wallet` | Admin | — | Platform / scoped IDs | Live administrator | `WalletOverview` |
| `GET /analytics/admin/recent` | Admin | — | Platform / scoped IDs | Live administrator | `RecentReport` |
| `GET /analytics/merchant/overview` | Owner | — | Own merchant | Live owner / authorized history | `MerchantOverview` |
| `GET /analytics/merchant/dashboard` | Owner | — | Own merchant; optional owned branch | Live owner / authorized history | `MerchantDashboard` |
| `GET /analytics/merchant/customers` | Owner | — | Own merchant | Live owner / authorized history | `CustomersReport` |
| `GET /analytics/merchant/branches` | Owner | — | Own merchant | Live owner / authorized history | `PerformanceReport` |
| `GET /analytics/merchant/employees` | Owner | — | Own merchant | Live owner / authorized history | `PerformanceReport` |
| `GET /analytics/merchant/leaderboard` | Owner | — | Own merchant | Live owner / authorized history | `Leaderboard` |
| `GET /analytics/merchant/loyalty` | Owner | — | Own merchant | Live owner / authorized history | `LoyaltyReport` |
| `GET /analytics/merchant/wallet` | Owner | — | Own merchant | Live owner / authorized history | `WalletOverview` |
| `GET /analytics/merchant/marketing` | Owner | — | Own merchant | Live owner / authorized history | `MarketingOverview` |
| `GET /analytics/merchant/recent` | Owner | — | Own merchant | Live owner / authorized history | `RecentReport` |
| `GET /analytics/employee/overview` | Employee | `field-level grants` | Assigned branch | Live account / employee coverage | `EmployeeOverview` |
| `GET /analytics/employee/leaderboard` | Employee | `customers.create (registrations) or loyalty.earn / loyalty.transactions.view (visits)` | Assigned branch | Live account / employee coverage | `Leaderboard` |
| `POST /apple-wallet/v1/devices/{deviceLibraryIdentifier}/registrations/{passTypeIdentifier}/{serialNumber}` | Apple pass token | — | Provider protocol / scoped registration or pass | Apple enabled | `Status and headers` |
| `DELETE /apple-wallet/v1/devices/{deviceLibraryIdentifier}/registrations/{passTypeIdentifier}/{serialNumber}` | Apple pass token | — | Provider protocol / scoped registration or pass | Apple enabled | `Status and headers` |
| `GET /apple-wallet/v1/devices/{deviceLibraryIdentifier}/registrations/{passTypeIdentifier}` | Apple device registration | — | Provider protocol / scoped registration or pass | Apple enabled | `SerialNumbers` |
| `GET /apple-wallet/v1/passes/{passTypeIdentifier}/{serialNumber}` | Apple pass token | — | Provider protocol / scoped registration or pass | Apple enabled | `Signed pass / protocol status` |
| `POST /apple-wallet/v1/log` | Public | — | Provider protocol / scoped registration or pass | Public policy | `Status and headers` |

The standalone Wallet worker uses the restricted runtime database role and provider-scoped credentials. It has no browser session or public worker endpoint. Jobs recheck tenant, branch coverage, and applicable consent before delivery.
