# LoyaltySaaS

LoyaltySaaS is a commercial multi-tenant loyalty platform under development. The backend provides merchant and branch management, customer enrollment and recovery, loyalty points, rewards, Wallet integrations, subscriptions, and analytics.

## Repository

- `LoyaltySaaSAPI` contains FastAPI, Pydantic Settings, SQLAlchemy 2 with asyncpg, Alembic, PyJWT, Argon2id, Redis, and pytest. Its features cover authentication, authorization, users, merchants, branches, customers, loyalty, and rewards. `app/db/database.py` supplies the engine and request sessions for the API and Alembic. `app/core` holds application-wide configuration, logging, Redis, request limits, and security primitives.
- `LoyaltySaaSUI` contains the React, TypeScript, Vite, and ESLint starter. Production builds are served by Nginx.
- The root Compose files define separate development and production environments. PostgreSQL 17, Redis 8, and uploaded files use named volumes.

## Development

Install Docker with the Compose plugin. Python 3.13 is used in the API image and Node 22 in the UI image. A host Python or Node installation is unnecessary for the Docker workflow.

Copy `.env.example` to `.env` for a new checkout. Keep an existing local file if already configured. Set a randomly generated signing secret with at least 32 bytes for HS256, 48 for HS384, or 64 for HS512. The example database password is for local development. Start and check the stack from the repository root.

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
docker compose logs api
```

The API and development docs are at `http://localhost:8000` and `http://localhost:8000/docs`. Vite listens on `http://localhost:5173` and proxies `/api/v1` to `VITE_API_PROXY_TARGET`. The default target inside Compose is `http://api:8000`. Adminer is available locally at `http://localhost:8080`.

`GET /health/live` reports process liveness. `GET /health/ready` checks PostgreSQL and Redis within a bounded timeout and returns 503 when either dependency is unavailable. Ordinary API responses carry a server-generated `X-Request-ID`, also present in JSON application logs.

## Administrative accounts

- **Super Admin** accounts are created and recovered on a trusted server terminal. Super Admins create merchants with a primary owner and first branch, add branches, manage owner accounts, edit slugs, and control merchant and branch status.
- **Merchant Owners** belong to one merchant and can access all its branches. They can edit their merchant and branches, including branch proximity settings. They manage employee profiles, passwords, status, single-branch assignments, and assignable permissions within their merchant.
- **Employees** belong to one merchant and one branch. They start with no permissions. `branch.read` grants access to their assigned active branch. Customer permissions grant the corresponding operations across their own merchant's customer records while the employee's assigned branch is active. PostgreSQL supplies current grants on protected requests.

There is no default Super Admin. From a terminal with Docker Compose:

```sh
docker compose exec api python -m app.features.users.cli create
docker compose exec api python -m app.features.users.cli reset-password
```

For production, use the same `exec api` commands with `docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml`. The prompts collect the password twice without echoing it. Passwords are accepted only on a terminal that supports hidden input. Reset revokes every session of the target Super Admin.

## Authentication and APIs

Login takes a username and password. Usernames are normalized and matched case-insensitively, and email is a profile field. Login and refresh return the safe user profile and set HttpOnly cookies. The access cookie is scoped to `/api/v1` and the refresh cookie to `/api/v1/auth`. Production requires Secure cookies. Send credentials with browser API calls and configure `CORS_ORIGINS` with the exact trusted origins. Cookie-authenticated writes require a matching `Origin` header.

Defaults are 30 minutes for access and one day for refresh. Each login creates a separate session. Refresh rotates the cookie without extending the session. Reusing a signed older generation revokes that session, including its access tokens. Clients should serialize refresh. Every protected request checks the active account, session, and applicable merchant and branch in PostgreSQL. Login and refresh also lock applicable status rows so status changes and session creation cannot bypass one another. Optional `JWT_ISSUER` and `JWT_AUDIENCE` enable corresponding JWT checks.

| Method and path under `/api/v1` | Function |
|---|---|
| `POST /auth/login`, `POST /auth/refresh` | Start or refresh a device session |
| `GET /auth/me` | Return the authenticated identity and applicable permissions |
| `PATCH /auth/me` | Verify the current password and save all profile fields together. A changed email also requires `email_verification_id` from the current session. |
| `POST /auth/me/email-verification` | Request a localized code using `email` and `language`. Returns the challenge, expiration, resend time, and delivery status. |
| `POST /auth/me/email-verification/verify` | Verify the new `email`, `challenge_id`, and six-digit `code`. The challenge then authorizes one profile save for up to five minutes within the original code lifetime. |
| `DELETE /auth/me/email-verification` | Invalidate the provided `challenge_id` in the current session. |
| `POST /auth/logout`, `POST /auth/logout-all` | Revoke the current device or all devices |
| `PUT /auth/password` | Change one's password using `current_password`, `new_password`, and `password_confirmation` |
| `GET /merchant-owners` | Search, filter, sort, or page existing Merchant Owners |
| `GET /merchant-owners/{user_id}`, `PATCH /merchant-owners/{user_id}` | Read or update a Merchant Owner profile |
| `PUT /merchant-owners/{user_id}/status` | Set `is_active`, revoking sessions on deactivation |
| `PUT /merchant-owners/{user_id}/password` | Reset a Merchant Owner password using `new_password` and `password_confirmation` |

The `/merchant-owners` endpoints require the Super Admin role. New owners are provisioned through `POST /merchants`. The old standalone owner creation, `/admins`, and `/auth/password/verify` paths are retired.

## Merchants, branches, and employees

| Path under `/api/v1` | Access and operations |
|---|---|
| `/merchants`, `/merchants/{merchant_id}` | Super Admin lists, creates, reads, and updates merchants. Creation expects `owner` and `first_branch` objects and commits all three records together. |
| `GET /merchants/{merchant_id}/owner` | Super Admin reads the existing owner assigned to the requested merchant. |
| `/merchants/{merchant_id}/status`, `/merchants/{merchant_id}/logo` | Super Admin sets status or reads and replaces a logo. |
| `/merchants/{merchant_id}/branches[/{branch_id}]` | Super Admin lists, adds, reads, and updates branches, including coordinates. Proximity settings on an existing branch require the owner. `PUT /{branch_id}/status` changes branch status. |
| `/my/merchant`, `/my/merchant/logo` | Owner reads or updates their merchant and reads or replaces its logo. The owner profile patch controls neither slug nor status. |
| `/my/branches[/{branch_id}]` | Owner lists, reads and updates their branches. Employees with `branch.read` can read their own branch by ID. |
| `/my/employees[/{user_id}]` | Owner lists, creates, reads and updates employees within the authenticated merchant. |
| `/my/employees/assignable-permissions`, `/my/employees/{user_id}/{branch,permissions,password,status}` | Owner reads the assignable catalog and changes assignments, credentials, or account status. Replacing permissions with an empty list clears the grants. |

Merchant and branch list endpoints support paging, search, status filters and allowlisted sorting. Employee lists also filter by branch. The authenticated database record supplies tenant scope. IDs in paths and filters narrow queries within that scope.

Deactivating a merchant revokes sessions for its owner and employees. Deactivating a branch revokes only assigned employees' sessions. Disabling an employee, changing an employee's branch, or changing an account's password revokes that account's sessions. Reactivation preserves independent merchant, branch and account states and requires a fresh login. Permission changes are evaluated on the next protected request.

Branch working hours use day keys `mon` through `sun` with lists of `{"opens":"09:00","closes":"17:00"}` intervals. A closing time earlier than its opening time represents an overnight interval in `Asia/Hebron`. Enter both coordinates together or leave both blank. Enabled proximity requires coordinates. The radius defaults to 100 meters, and Apple uses a generated message when the branch has no custom message.

### Administrative email verification

Configure `BREVO_API_KEY`, `BREVO_SENDER_EMAIL`, and `BREVO_SENDER_NAME` on the API. Verify the sender in Brevo and set `BREVO_LOGO_URL` in production to an unauthenticated public HTTPS URL for the shipped `eta-email.png` or equivalent approved ETA artwork. The email still identifies ETA Technology when a client blocks remote images. Development can use a text wordmark when no public image URL is configured. The rolling `BREVO_DAILY_LIMIT` defaults to 250 sends and cannot exceed 300. Set it below the allowance available after other application usage on the same Brevo account. [Brevo transactional email](https://developers.brevo.com/reference/send-transac-email) · [Brevo Free-plan limits](https://help.brevo.com/hc/en-us/articles/208580669-FAQs-What-are-the-limits-of-the-Free-plan)

Alembic revision `0013_email_change` stores one session-bound challenge per account. Run migrations before applying `deploy/runtime-grants.sql`. The API stores only a keyed digest of the code, applies a 10-minute lifetime, a 60-second resend cooldown and five attempts, and checks the destination again during final save. Verification and delivery limits use Redis. Expired rows are pruned in bounded batches on new send requests. Downgrade discards pending challenges. A provider timeout or ambiguous server response leaves the current code usable in case the email arrives. The API does not retry an ambiguous send.

### Optional translation assistance

`GET /translation-assistance` reports availability to active Super Admins. `POST /translation-assistance` accepts approved merchant and branch fields, `source` (`ar` or `en`), `text`, and explicit `public_content: true`. The API enforces field limits and a 500-byte UTF-8 maximum, filters recognizable contact or credential patterns, and rejects duplicate requests in flight. It forwards neither the user's IP nor identity to MyMemory. The administrator must keep personal names and private data out of the request.

`MYMEMORY_ENABLED` defaults to off. Production also requires `MYMEMORY_ALLOW_PRODUCTION`, which should stay off until the provider terms and privacy requirements are approved for the intended use. MyMemory documents 5,000 characters per day anonymously or 50,000 with a valid contact email. Set `MYMEMORY_CONTACT_EMAIL` to the authorized company contact or use the configured Brevo sender fallback. `MYMEMORY_DAILY_BYTES` and `MYMEMORY_USER_DAILY_BYTES` enforce conservative Redis byte budgets. MyMemory describes long-term retention and third-party processing and restricts resale as-is. Keep use limited to explicitly approved public text. [MyMemory API](https://mymemory.translated.net/doc/spec.php) · [Usage limits](https://mymemory.translated.net/doc/usagelimits.php) · [Terms](https://mymemory.translated.net/terms-and-conditions)

Logo replacement accepts a multipart `file` with a single-frame PNG or JPEG up to 4 MiB. The server re-encodes the image as PNG, saves it in the merchant's managed uploads directory, and serves it through the authorized logo endpoints. The uploads directory should remain private. Back up it and the database together. Interrupted filesystem operations may leave unreferenced files for review.

## Customers, enrollment, and recovery

Customers belong to a merchant and retain their original registration branch. Owners choose an active branch during manual registration. Employees register at their assigned branch. Owners have all customer permissions, and can grant employees `customers.view`, `customers.create`, `customers.update`, `customers.recover`, and `customers.change_status` independently.

| Path under `/api/v1` | Access and operations |
|---|---|
| `GET /my/branches/{branch_id}/registration` | Owners obtain the branch's permanent enrollment URL and PNG QR data URI. Employees with `customers.create` can obtain the link for their assigned branch. |
| `GET /public/customers/enroll/{code}` | Returns the bilingual merchant and branch names, logo availability, and consent version for an active, covered enrollment link. |
| `GET /public/customers/enroll/{code}/logo` | Serves the current normalized merchant PNG only when that branch's enrollment link is eligible. |
| `POST /public/customers/enroll/{code}` | Accepts `full_name`, `phone`, `date_of_birth` and optional promotional consent. New and duplicate submissions receive the same acknowledgment. Customers seeking an existing registration can contact the merchant for recovery. |
| `GET /public/customers/wallet-session`, `DELETE /public/customers/wallet-session/promotional-consent` | Opens the browser card or withdraws promotional consent for the customer and merchant bound to the current proof. |
| `GET /my/customers`, `GET /my/customers/{customer_id}`, `POST /my/customers` | Scoped listing, details, and manual registration. Lists support name or phone search, status and registration-branch filters, sorting, and pagination. |
| `PATCH /my/customers/{customer_id}`, `PUT /my/customers/{customer_id}/status` | Change name or phone, or set active status. |
| `POST /my/customers/{customer_id}/recovery-links` | Issue a new link after staff have verified the customer's identity and submitted `identity_verified: true`. |
| `POST /public/customers/recovery/consume` | Redeem a recovery token once using a JSON `token` body. Returns 204 on success. |
| `GET /merchants/{merchant_id}/customers[/{customer_id}]`, `GET /merchants/{merchant_id}/customers/count` | Read-only, audited Super Admin access. The count endpoint accepts an optional `registration_branch_id`. |

The phone parser interprets local numbers in the Palestinian numbering plan and accepts explicit international prefixes with `+` or `00`. Numbers are stored in E.164 format. Explicit country codes are kept distinct and format validation does not verify that a customer owns a number.

Public and manual registration accept an optional birth date on or before the current Asia/Hebron date. The API does not return birth dates in customer listings, Wallet responses or provider payloads. PostgreSQL enforces phone uniqueness per merchant, so concurrent equivalent registrations keep a single original record.

Enrollment and recovery writes require a trusted browser origin. Public limits use Redis and work with client addresses from trusted proxies. Only a fresh registration or successful recovery produces a valid encrypted HttpOnly customer proof, scoped to the public customer API and its merchant. Duplicate enrollment sets an indistinguishable placeholder with no authorization. There is no public lookup route for a customer's ID or phone. Staff must verify identity independently before delivering a recovery link.

Recovery links expire after `CUSTOMER_RECOVERY_TTL_SECONDS` (600 seconds by default). `/recover` reads the token from the fragment and removes it from browser history before redemption. Only token hashes are stored. A replacement link, phone change, or deactivation revokes outstanding recovery tokens. Reactivation does not restore them. The browser card remains usable through an authorized enrollment or recovery even if a native Wallet provider is unavailable.

Audit events persist staff mutations, Super Admin support reads and counts, and recovery issuance, revocation, and consumption. A public consumption records the issuer separately. New phone-change events record the action and scoped IDs without copying phone numbers. PostgreSQL guards the audit table against updates, deletes, and truncation. Restrict database and backup access because historical audit records can contain personal information.

## Loyalty programs and balances

Every merchant starts with a shared program across all branches.

| Setting | Default |
|---|---|
| `earning_mode` | `PURCHASE_BASED` |
| `purchase_amount_per_rule` | `10` |
| `points_per_rule` | `1` |
| `rounding_mode` | `FLOOR` |
| `currency` | `ILS` |
| `minimum_purchase_amount` | `0` |
| `maximum_points_per_transaction` | `null` (unlimited) |

In `PURCHASE_BASED`, the server computes `purchase_amount / purchase_amount_per_rule × points_per_rule` using Decimal. `FLOOR` rounds down, `ROUND` rounds to the nearest integer with halves rounded up, and `CEIL` rounds up. `VISIT_BASED` uses `points_per_rule` and `MANUAL` requires `manual_points` as a positive integer. A positive minimum requires an amount in every mode. Purchases below the minimum earn zero points. The optional maximum caps the eligible integer result. Amounts accept up to 14 whole digits and four decimal places. Use an uppercase currency from the current ISO 4217 list. Purchase amounts can be sent as decimal strings. [SIX currency data](https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html)

Only the Merchant Owner can change settings. An effective change increments the configuration version and records the old and new settings in the audit log. A no-op keeps the version. Every earning keeps its settings snapshot and original currency, so changes apply prospectively. Points have no expiration.

| Path under `/api/v1` | Access and operations |
|---|---|
| `GET`, `PATCH /my/loyalty/settings` | Owner reads or updates the merchant's configuration. Set `maximum_points_per_transaction` to `null` to clear the cap. |
| `POST /my/loyalty/customer-lookup` | `loyalty.earn` identifies an active customer in the merchant using `{"loyalty_code":"…"}`. Existing name and phone search uses `GET /my/customers` with `customers.view`. |
| `POST /my/loyalty/earn/preview` | `loyalty.earn` reads the calculated points, before and after balances, applicable amount and currency, and settings version. |
| `POST /my/loyalty/transactions` | `loyalty.earn` confirms an earning using server-side calculation. |
| `GET /my/loyalty/transactions[/{transaction_id}]` | `loyalty.transactions.view` reads the ledger within the actor's branch scope. |
| `POST /my/loyalty/transactions/{transaction_id}/reversals` | `loyalty.reverse` records a full reversal with `reason` and `idempotency_key`. |
| `GET /merchants/{merchant_id}/loyalty/{settings,statistics,transactions}` | Audited Super Admin reads for an explicit merchant. `GET /merchants/{merchant_id}/loyalty/transactions/{transaction_id}` reads a single ledger entry. |

Owners have all three loyalty permissions and supply an active `branch_id` for preview, confirmation, and reversal. Employees use their assigned active branch and can earn for customers registered anywhere in their merchant. Employees view and reverse transactions in their branch with the corresponding grant. A reversal that crosses branches is visible in the owner's and Super Admin's history. The loyalty code is an opaque customer identifier, issued once and accepted only by the authenticated lookup. Staff with both `customers.view` and `loyalty.earn` can get it from customer details.

1. Preview with `customer_id`, the applicable `branch_id`, `purchase_amount`, and `manual_points` when required by the configuration.
2. Confirm with the same operation inputs, the preview's `settings_version` and `balance_before` as `expected_balance_before`, and a new UUID `idempotency_key`.
3. If the server returns 409 because the settings or balance changed, fetch a new preview before confirming. For an uncertain submission, resend the same inputs and key. An authorized identical retry returns the original result. Changing the operation data with the same merchant key returns 409.

Earnings require an active customer. An authorized reversal can correct a recorded earning after the customer is deactivated. Earnings and reversals atomically apply the customer balance and append a ledger entry. Reversals retain the original amount, currency, and settings. Each earning can be reversed once, including zero-point purchases. If the current balance cannot cover the original points, the reversal returns 409. Staff POST and PATCH requests require a trusted origin. Redis limits lookup, preview, confirmation, reversal, and settings writes per actor.

On customer details, `loyalty` contains the merchant-wide balance, the latest effective visit, visit and earned-point totals, visited branch IDs, monetary statistics, and paginated history. Staff need both `customers.view` and `loyalty.transactions.view` to see this section. Employee history and visit statistics use the assigned branch. Super Admin customer reads are audited. `history_page` and `history_page_size` control the embedded history. The ledger list supports `page`, `page_size`, `customer_id`, `branch_id`, `transaction_type`, `created_from` (inclusive), `created_before` (exclusive), and sorting by `created_at` or `points_delta`. Send date bounds with a time zone.

Effective statistics exclude reversed earnings. Zero-point earnings remain visits and count as purchases when they carry an amount. An absent amount counts as a visit and is excluded from purchase totals and averages. Purchase counts, totals, and averages are returned for each currency, with averages rounded to four decimal places. Both ledger entries remain in authorized history after reversal.

### Points and stamps

Each merchant has one active loyalty program. Existing programs, rewards, and transactions retain the points unit. The merchant owner can switch when all customer and branch balances are zero. The server locks the program, checks the requested settings version, preserves the previous earning rules, and keeps the original ledger, card IDs, and branch attribution. Transactions expose their recorded unit and can be filtered by it. Unit totals use the selected unit or the merchant’s active unit.

Purchase, visit, quantity, and manual earning use whole units. Quantity-based stamps use eligible product names and purchased quantities checked by the server for the selected branch. The ledger keeps a snapshot of each purchased product used in the calculation. Product edits invalidate outstanding previews. A 10-stamp reward uses 10 stamps from a balance of 13 and leaves 3.

Use **Loyalty Program → General** to change the unit and **Earning** to manage eligible products. The branch design editor supports up to 12 visible positions, six symbols per design, colors for collected and uncollected stamps, and a normalized PNG/JPEG upload up to 512 pixels per side. The visible positions never cap the ledger balance. The private browser card shows the current balance, card code and reward requirements. Apple uses signed strip artwork, and Google uses an object-level hero image with a shared, versioned artwork URL containing no customer identifiers. Both link to `/rewards/{slug}` for current rules, rewards, and participating branches.

## Rewards and redemption

An owner configures a merchant-wide reward using a name, optional description and image, reward type, positive required points, type-specific value, and active status. New rewards are active by default. A voucher represents an immediate shopping benefit. Staff record point redemption, and the merchant delivers the reward or applies its benefit.

| Reward type | Value |
|---|---|
| `FREE_ITEM` | No value |
| `VOUCHER` | Positive monetary amount |
| `PERCENTAGE_DISCOUNT` | Greater than zero and at most 100 |
| `FIXED_DISCOUNT` | Positive monetary amount |
| `CUSTOM` | No value |

Monetary rewards use the merchant's loyalty currency when they first become monetary. Updating a monetary reward keeps its assigned currency. Each redemption snapshots the reward name, description, type, cost, value and currency. Editing, deactivating or replacing a catalog image leaves the snapshot intact. Rewards with any redemption history must be retained, including when every redemption has been reversed. Unused rewards can be deleted. Owners upload PNG or JPEG images up to 4 MiB and can replace or clear them through the image endpoint.

| Path under `/api/v1` | Access and operations |
|---|---|
| `GET`, `POST /my/rewards` | List for owners or `rewards.view`. Create for owners. Lists support search, type and status filters, pagination, and sorting. |
| `GET`, `PATCH`, `DELETE /my/rewards/{reward_id}` | Scoped details with `rewards.view`. Owners edit, change `is_active`, or delete unused rewards. |
| `GET`, `PUT`, `DELETE /my/rewards/{reward_id}/image` | Read with `rewards.view`. Owners replace a multipart `file` or remove the catalog image. |
| `POST /my/rewards/customer-lookup` | Resolve an active customer by `loyalty_code` or `search` for name or phone. Requires `rewards.redeem` and returns only the matching customer IDs and names. |
| `POST /my/rewards/redemptions/preview` | Preview active rewards, eligibility and balances, using `customer_id` and optionally `reward_id`, `page` and `page_size`. Requires `rewards.redeem`. |
| `POST /my/rewards/redemptions` | Confirm a selected reward using the preview revisions and a UUID `idempotency_key`. Requires `rewards.redeem`. |
| `GET /merchants/{merchant_id}/rewards[/{reward_id}]`, `GET /merchants/{merchant_id}/rewards/{reward_id}/image` | Audited, read-only Super Admin support. |

Owners implicitly hold both reward grants and choose an active `branch_id` for preview and confirmation. Employees use their assigned active branch. Staff writes and lookup require a trusted origin. Redis limits redemption lookup, preview and confirmation per actor.

`allow_cross_branch_redemption` defaults to `true` and is updated through `PATCH /my/loyalty/settings`. With it enabled, redemption at an active branch first spends that branch's points and then spends the remaining source balances in ascending branch UUID order. Historic source balances remain available under this setting if a source branch is deactivated. With it disabled, only the operating branch's points are available. Changing the setting keeps every branch balance and bumps the settings version. The client supplies neither deductions nor allocations.

Preview returns `points_balance`, `redeemable_balance`, active rewards with `eligible`, and `expected_remaining_balance` for an eligible selected reward. Confirm with `customer_id`, `reward_id`, the same branch context, `settings_version`, `reward_revision`, `balance_revision`, and a new `idempotency_key`. If revisions have changed, the response is 409 and a new preview is needed. An authorized identical retry returns its original result. A write updates the customer total, affected branch balances, ledger, immutable allocations and audit record in one transaction.

The existing loyalty reversal endpoint requires `loyalty.reverse` and a reason. An earning reversal draws only from the original earning branch and fails if those points have since been spent. A redemption reversal requires `benefit_reversed_confirmed: true`, meaning staff confirmed that the benefit was withheld or reversed. It restores the exact original allocations, even after catalog changes, a settings change or a source branch deactivation. Each reversal is full, linked to its original, and idempotent. The original transaction stays in the ledger.

Customer loyalty details include merchant-wide points, visible branch balances, and effective redeemed points and redemption counts. Owners and support staff can supply `redemption_branch_id` to see the redeemable balance at an active branch. Employees automatically get their assigned branch. Use `redemption_page` and `redemption_page_size` for the embedded redemption history or `transaction_type=REDEEM` in the existing ledger list. Reversed redemptions are excluded from effective statistics. Redemptions do not affect visits or currency-separated purchase totals. Employees see transaction history only within their permitted branch and see only their own branch's allocations on visible entries.

## Apple Wallet

Each merchant has one store card design. The default uses the merchant name and readable colors. Owners can change the title and colors and manage one strip image. The pass reuses the merchant logo and falls back to a generated icon when that logo is absent or unsuitable. Original images are validated and retained through the existing upload storage. Apple-sized PNGs and signed pass packages are generated in memory.

The front uses the existing opaque loyalty code in a QR barcode and shows the aggregate customer balance. Purchase, visit, and manual earning rules on the back come from current loyalty settings. The rewards link uses `PUBLIC_BASE_URL/rewards/{slug}`. The future frontend can use the public catalog API below.

| API under `/api/v1` | Access |
|---|---|
| `GET`, `PATCH /my/merchant/card-design` | Merchant Owner. Patch accepts `card_title_ar`, `card_title_en`, and colors `background_color`, `foreground_color`, and `label_color` in `#RRGGBB` format. |
| `GET`, `PUT`, `DELETE /my/merchant/card-design/strip-image` | Merchant Owner. `PUT` accepts multipart `file`, a single-frame PNG or JPEG up to 4 MiB and 4096 pixels per side. |
| `GET /merchants/{merchant_id}/card-design[/strip-image]` | Audited Super Admin support. |
| `GET /my/customers/{customer_id}/wallet` | Merchant Owner or employee with `customers.view`. |
| `GET /merchants/{merchant_id}/customers/{customer_id}/wallet` | Audited Super Admin support. |
| `POST /public/customers/apple-wallet/{slug}` | Valid HttpOnly customer proof and trusted origin. Returns a private `.pkpass` download. |
| `GET /public/merchants/{slug}/rewards` | Public active rewards of an active merchant. Accepts `page` and `page_size`. |
| `GET /public/merchants/{slug}/rewards/images/{image_key}` | Public image URLs returned by the active catalog. |

`pass_created_at` indicates that the database identity exists. `device_registration_reported` indicates that Apple reported at least one current registration. The status API omits serials, tokens, and device identifiers. Customers acquire a proof from existing branch enrollment or by consuming a staff-issued one-time recovery link. Proofs expire and are revoked on identity or activation changes under the existing customer rules. Merchant deactivation revokes browser proofs and outstanding links. Reissue preserves the serial, pass token, QR code, balance, and history.

The configured Web Service URL ends with `/apple-wallet`. Apple appends `/v1` to that base.

| Apple Web Service path under `/apple-wallet/v1` | Response |
|---|---|
| `POST /devices/{device}/registrations/{passType}/{serial}` | `201` for a new registration, `200` for an existing registration. Body uses `pushToken`. |
| `GET /devices/{device}/registrations/{passType}` | `200` with `serialNumbers` and `lastUpdated`, or `204`. Uses optional `passesUpdatedSince`. Apple sends the device identifier as the device credential. |
| `GET /passes/{passType}/{serial}` | Signed current pass or `304`. Accepts `If-Modified-Since` and returns `Last-Modified`. |
| `DELETE /devices/{device}/registrations/{passType}/{serial}` | Idempotent `200`. Removes the device when its final registration is gone. |
| `POST /log` | `200` for a bounded `logs` array. Only the message count is recorded. |

Registration, unregistration, and pass retrieval require `Authorization: ApplePass <token>`. Tokens are encrypted using a dedicated Fernet key and bound to their serial numbers. The API returns signed passes with `Cache-Control: no-store`. When a customer or merchant is inactive, installed passes continue to authenticate and receive a voided copy. Reactivation restores the ordinary view with the same identity. Disabling a branch leaves the pass active.

PostgreSQL updates the pass revision and enqueues work in the same transaction as a visible change. This includes balance changes from earning, redemption, and either reversal, customer names and status, and merchant information, status, branding, and earning rules. A change that leaves pass content the same, such as a zero-point earn, leaves the revision alone. Merchant-wide changes use a set-based update. A transaction-held advisory lock serializes the global sequence so a cursor cannot skip a later commit. HTTP dates use a separate monotonic revision to avoid stale `304` responses when updates share a second.

The Wallet worker runs from the API image. It claims eight jobs at a time, pages device registrations, and sends at most eight concurrent requests over reusable HTTP/2 connections. It uses the signing certificate and key for certificate-based APNs authentication, the Pass Type ID as the topic, and an empty JSON object. Apple Wallet pass updates use production APNs. The worker respects retry guidance, backs off with jitter, and makes up to five attempts per revision. A failed delivery can replay signals to devices that already received one. A five-minute lease allows crash recovery, and stale workers cannot finalize a reclaimed job. Completed jobs expire after one day and failed jobs after 14 days. Monitor worker exit status and sanitized `wallet_update_failed` events. Apple accepting a signal is distinct from a device downloading the pass.

See [Apple Wallet Web Service](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes), [Pass package format](https://developer.apple.com/library/archive/documentation/UserExperience/Conceptual/PassKit_PG/Creating.html), and [APNs response handling](https://developer.apple.com/documentation/usernotifications/handling-notification-responses-from-apns).

### Wallet configuration and credentials

- Set `APPLE_WALLET_ENABLED=true`, `APPLE_TEAM_ID`, `APPLE_PASS_TYPE_ID`, and `APPLE_WEB_SERVICE_URL=https://your-api.example/apple-wallet`. Set `PUBLIC_BASE_URL` to the public frontend. Use the one platform Pass Type ID for all merchants. Set `APPLE_APNS_ENABLED=true` to run the worker. The Apple production APNs host is fixed.
- Set `APPLE_CREDENTIALS_DIR` to the external PEM directory for the Compose overlay. Use a forward-slash drive path such as `D:/secrets/apple` on Windows and an absolute path such as `/srv/loyaltysaas/secrets/apple` on Linux. The overlay mounts `pass.pem`, `pass-private.key`, `wwdr.pem`, and `apple-root.pem` individually, read-only, into the API and worker. The corresponding `APPLE_CERT_PATH`, `APPLE_KEY_PATH`, `APPLE_WWDR_CERT_PATH`, and `APPLE_ROOT_CERT_PATH` defaults are in `.env.example`. On Linux, restrict the private key to a trusted owner or group and give production UID/GID `10001` read access without making it world-readable. Restrict access to the directory on Windows with NTFS ACLs.
- Generate `APPLE_TOKEN_ENCRYPTION_KEY` with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` and store it directly in protected configuration. Back it up separately with the database recovery material. An arbitrary replacement key cannot read existing pass tokens. A planned rotation needs a coordinated re-encryption of the stored ciphertexts with the old and new keys before the API and worker restart. Pass tokens remain the same across certificate renewal. Renew the certificate for the same Pass Type ID and restart both processes before it expires.
- Start the stack with the Wallet overlay and profile. The API and worker use the same image, and migrations run before the worker starts. Leaving Wallet disabled allows the ordinary API to run without certificates or an APNs worker.

```sh
docker compose -f docker-compose.yml -f docker-compose.wallet.yml --profile wallet up -d --build api wallet-worker
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml -f docker-compose.wallet.yml --profile wallet up -d --build api wallet-worker
```

Verify the certificate chain and inspect its dates locally. The application also checks the private key match, validity, Pass Type ID and Team ID at startup.

```sh
openssl verify -CAfile apple-root.pem -untrusted wwdr.pem pass.pem
openssl x509 -in pass.pem -noout -dates -subject
```

Use the existing TLS reverse proxy to route `/apple-wallet/v1/` to the API without rewriting it. Forward `Authorization` and `If-Modified-Since`, return `Last-Modified`, disable caching, and disable or redact access logs for these routes so device-library identifiers never enter the logs. Keep PostgreSQL, Redis, and administrative services off public listeners. Apple’s public HTTPS URL can be a temporary tunnel with explicit approval for a controlled test. Use a permanent HTTPS domain for production. Passes created with a temporary URL may need to be downloaded again with the production URL. Real signing credentials establish signing capability. Apple membership and live APNs availability need separate verification.

### Controlled iPhone test

1. Start the API and worker against a disposable database. Configure an approved, reachable HTTPS route to the Wallet Web Service. Confirm both processes start.
2. Create a test merchant and owner, and use an active branch registration code. Submit enrollment to `POST /api/v1/public/customers/enroll/{code}` with a trusted origin. Keep the returned HttpOnly cookie in the same browser session or a private cookie jar. POST to the issuance route and transfer the `.pkpass` privately to the iPhone. Tap **Add** and check that staff Wallet status reports Apple registration. A simulator can inspect a signed package but cannot validate live push registration.
3. Earn points and confirm the new balance appears. Redeem an active reward and confirm the deduction. Reverse both transactions with the existing API, confirming benefit reversal for the redemption, and check the two resulting balances.
4. Change the card title, colors or strip image, and verify the installed pass updates. Disable and reactivate the customer, then repeat for the merchant. Apple Wallet should show an inactive pass while disabled. It can keep the installed pass on the device.
5. Remove the pass. Ask staff to issue a new recovery link and consume it using the existing recovery API. Reissue the pass and check in private local tooling that its serial and QR code match the original. Reinstall it and confirm Apple registers it again. Delete the test downloads and cookie jar after verification.

If a device fails to register, verify the signed `webServiceURL`, HTTPS trust, trusted routing, and the Apple status code. If registration works but the device does not update, inspect the sanitized worker reason, retry schedule, certificate validity, Apple membership, and outbound access to production APNs on TCP 443. Check that account and device still have a registration. Test a manual refresh to distinguish pass retrieval from delivery of the push signal.

## Google Wallet and shared Wallet contracts

Google Wallet uses the same customer proof, loyalty code, aggregate balance, merchant card design, and rewards link as Apple Wallet. PostgreSQL creates one stable opaque Google class ID per merchant and one object ID per customer on demand. Class-level rendering uses the design title, merchant name, logo, color, and optional hero image. Google controls foreground, label color, and layout. Google’s points balance uses a decimal string to preserve the full integer value.

| Route under `/api/v1` | Contract |
|---|---|
| `GET /public/wallet/capabilities` | Returns `apple_available`, `google_available`, and `google_supports_text_and_label_colors`. Availability reflects enabled configuration. |
| `POST /public/customers/google-wallet/{slug}` | Uses the same HttpOnly proof and trusted origin check as Apple issuance. The empty request body yields `200` and `{ "save_url": "…" }`. The response is `no-store`. |
| `GET /public/merchants/{slug}/wallet-assets/{kind}/{version}` | `kind` is `logo` or `strip`. Google receives only the generated PNG for the merchant’s current published asset. A new upload produces a different URL. |
| `GET /my/customers/{customer_id}/wallet` and `GET /merchants/{merchant_id}/customers/{customer_id}/wallet` | The Apple fields remain available. The new `google` object reports local identity creation, last observed class review, remote object provisioning, save-link generation time, synchronization, and the last observed `hasUsers` flag. |

Google issuance returns `401` for an absent, expired or revoked proof or an inactive identity, `404` if Google Wallet is disabled, `409` with `GOOGLE_CLASS_REVIEW_REQUIRED` if a class needs review, and `503` with `GOOGLE_WALLET_UNAVAILABLE` when provisioning cannot complete. Use `Retry-After` when present. The first authorized attempt submits the merchant class for review. An existing Draft class is submitted using its original identity. Issuance rechecks Google before creating or issuing an object and waits for class approval. Demo Mode remains subject to Google’s issuer-role and approved test-account rules.

An issued Google URL is bearer material. It may be forwarded or reopened under Google’s rules. The signed token references only the verified existing object. Keep the URL out of persistent query caches, storage, telemetry, debug output and error reporting. A generated link and Google’s last-observed `hasUsers` flag convey different information. The flag represents Google’s report at the most recent successful read or synchronization, with no per-device details.

Google class jobs update branding and earning information without fan-out. Customer changes and merchant activation changes queue absolute object state and balance for existing objects. The shared worker polls Apple and Google independently and retains its lease, retry, and cleanup policies. Redis resource locks coordinate Google API writes between issuance and worker processes. An ambiguous Google response delays retry and triggers a follow-up read of the latest desired state. Google does not document a revision precondition for loyalty PATCH requests, so long provider delays still require operational reconciliation. A successful Google API response confirms provider acceptance. PostgreSQL enforces eligibility throughout.

Use credentialed requests for enrollment, recovery and both issuance routes. A future frontend should present official provider buttons based on capabilities and optional device guidance. Handle loading, `401`, review-required, rate limiting and service failure distinctly. Open Google’s returned link transiently. Handle Apple’s existing binary `.pkpass` response as a download. Keep card navigation accessible and use one shared design editor. Preserve centralized HTTP refresh, bounded retries, typed schemas, tenant-scoped query keys and cache clearing on identity changes. Continue to use React, strict TypeScript, Vite, Tailwind CSS, shadcn/ui, React Router, TanStack Query, Axios, React Hook Form, Zod, Recharts where needed, Lucide and Sonner. Future frontend tests use Vitest, React Testing Library and Playwright.

### Google credential and deployment settings

Set `GOOGLE_WALLET_ISSUER_ID`, `GOOGLE_WALLET_PROJECT_ID`, `GOOGLE_WALLET_CREDENTIALS_PATH`, `GOOGLE_WALLET_ASSET_BASE_URL` and `PUBLIC_BASE_URL` before enabling Google. The asset URL is the public HTTPS API base, before `/api/v1`. The frontend URL is public HTTPS. `GOOGLE_WALLET_REQUEST_TIMEOUT_SECONDS` defaults to six seconds. Compose uses `GOOGLE_WALLET_CREDENTIALS_HOST_PATH` for a single read-only bind into the API and worker. Use a forward-slash Windows path such as `D:/secrets/google/service-account.json` or an absolute Linux path such as `/srv/secrets/google/service-account.json`. Give production UID or GID `10001` read access through restrictive permissions. The application loads the service account from that file and validates its project and Google OAuth endpoint at startup. OAuth and Wallet API availability are checked when used, independently of application readiness.

Apply the Apple and Google overlays independently or together. The Apple overlay uses the configured `APPLE_KEY_PATH` as the destination for the existing `pass-private.key` file. On the reverse proxy, route `/api/v1/public/merchants/*/wallet-assets/*` to the API over HTTPS and preserve the asset path. Keep Google credential JSON and Apple signing files outside Git and the build context.

```sh
docker compose -f docker-compose.yml -f docker-compose.wallet.yml -f docker-compose.google-wallet.yml --profile wallet up -d --build api wallet-worker
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml -f docker-compose.wallet.yml -f docker-compose.google-wallet.yml --profile wallet up -d --build api wallet-worker
```

### Production readiness

| Item | Current status | Production action and verification |
|---|---|---|
| Public API and frontend HTTPS | The root `.env` retains the local frontend URL. Apple Web Service and Google public asset URLs are blank. Both provider flags remain disabled in that file. | Configure permanent HTTPS origins and proxy the Apple Web Service, public assets and required public APIs. Verify their final URLs and certificate trust externally. Use a temporary tunnel only for approved, controlled tests. |
| Google issuer and class approval | OAuth, issuer lookup and read-only class listing passed. A class created by the earlier release was still Draft. | After an authorized deployment, retry with the designated test customer, check that Google approves the same merchant class and confirm that its images load. |
| Real Android and iPhone | Local backend and credential checks can confirm signing and API behavior. Device save, push and rendering are separate checks. | Run both tests below using a designated merchant, branch and customer. Verify the same balance and QR code on both cards. |
| Apple membership and certificate | Local verification uses the existing certificate chain. Membership and live APNs are controlled externally. | Confirm membership and plan renewal for the same Pass Type ID before certificate expiry. Verify installation and live APNs after renewal. |
| Key backup and Google credential rotation | Secrets remain in external files and protected configuration. | Back up the Fernet key separately and test restore. Rotate the Google key under the same authorized service account when required, then restart the API and worker and repeat read-only issuer verification. |
| Development values and demo accounts | The local frontend URL, controlled test accounts, local Docker ports and disposable test project settings are development values. | Use production CORS and cookie settings, trusted proxy ranges, private PostgreSQL and Redis, and reviewed public hosts. Verify no test credentials, demo links or temporary URLs enter production configuration. |

### Controlled Android test

1. Configure approved public HTTPS URLs, confirm an authorized Google test account or publisher approval, and start the API and shared worker.
2. Use a designated merchant, enroll a test customer, and request a Google save URL using the HttpOnly proof. If the page reports preparation, confirm class approval in the Console and retry. Open the URL privately with the authorized Google account and save the card.
3. Check the merchant title, logo, hero image if present, customer name, QR code and initial balance. Earn points, redeem a reward, reverse both transactions and verify each resulting balance after Google refreshes.
4. Change branding and verify the refresh. Disable and reactivate the customer, then the merchant. Observe Google’s inactive and active states and confirm the backend enforces activation independently.
5. Remove the card and use authorized recovery to reissue it. In private verification tools, confirm the same Google object identity, then re-add the card. Compare its QR code and points with the same customer’s Apple pass. Discard test links and downloads.

Provider references include [loyalty classes](https://developers.google.com/wallet/reference/rest/v1/loyaltyclass), [loyalty objects](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject), [Save JWTs](https://developers.google.com/wallet/reference/rest/v1/Jwt), [image guidance](https://developers.google.com/wallet/retail/loyalty-cards/resources/brand-guidelines), and [publishing access](https://developers.google.com/wallet/retail/loyalty-cards/getting-started/request-publishing-access).

## Wallet proximity and marketing

The Merchant Owner workspace at `/merchant/marketing` provides campaign management, audience estimates and notification history. Audience previews count active customers and separately show provider registration and current eligibility. Delivery rechecks consent, active coverage, saved-card status and provider approval. Birthday campaigns use recurring month and day in Asia/Hebron and recognize February 29 in leap years. No birthday values are returned in campaign responses.

`APPLE_WALLET_BALANCE_NOTIFICATIONS` requests a localized alert through the actual changed balance field in an active pass. `GOOGLE_WALLET_BALANCE_NOTIFICATIONS` asks Google to notify when the balance on an active saved object changes. Both default to false. Wallet and device settings control visible alerts, sound and screen wake. Google limits notification requests for each pass, and acceptance records a provider outcome.

Merchant owners configure proximity through `PATCH /api/v1/my/branches/{branch_id}` and inspect selection and synchronization with `GET /api/v1/my/merchant/proximity`. Super Admin support can inspect `GET /api/v1/merchants/{merchant_id}/proximity`. Proximity starts disabled. Enabling it requires coordinates. The default radius is 100 meters and the default Apple relevance text uses the merchant name. One card covers the merchant's eligible branches regardless of where the customer registered. The API reports omitted locations after selecting the first ten active, enabled branches by creation time and ID. When Apple selections have different radii, the pass uses the smallest selected radius. The proximity response evaluates `working_hours` in `Asia/Hebron`, including overnight periods, and reports unknown hours where no schedule exists. The providers receive locations for all selected branches throughout the week.

| Capability | Apple Wallet | Google Wallet |
|---|---|---|
| Nearby relevance | Up to ten locations on each active store card. Wallet decides whether and when to surface it. | Up to ten locations on the merchant's loyalty class. Wallet controls proximity behavior based on device settings and location permissions. |
| Radius and text | A single pass-wide maximum distance in meters, capped by Apple, and optional text per location. | Coordinates only. Google controls distance, dwell time and notification text. |
| Weekly hours | No recurring working-hours control documented for this store-card flow. | No recurring working-hours control documented for loyalty class locations. |
| Marketing and links | A registered pass can show a real loyalty offer or birthday greeting in its details. APNs requests a signed-pass refresh and Wallet may surface a genuine field-change alert. | Native `TEXT_AND_NOTIFY` supports a message with a related link in its body. Google allows up to three notification messages per pass in 24 hours and up to ten stored messages. |
| Reporting and device checks | Update jobs describe backend activity. Test pass installation, relevance and updates on a controlled iPhone with an authorized signing certificate. | Status reports the last synchronized class revision and approved class state. Confirm issuer publishing access or use authorized test accounts, obtain class approval, and test on Android. Provider acceptance does not establish device delivery. An inactive object moves to expired passes. Per-member suppression of shared class proximity is undocumented. |

[Apple pass fields and locations](https://developer.apple.com/documentation/walletpasses/pass) · [Apple lock-screen relevance](https://developer.apple.com/documentation/walletpasses/showing-a-pass-on-the-lock-screen) · [Apple field change messages](https://developer.apple.com/documentation/walletpasses/passfieldcontent) · [Google loyalty notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications) · [Google AddMessage](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject/addmessage) · [Google loyalty objects](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject) · [Google publishing access](https://developers.google.com/wallet/retail/loyalty-cards/getting-started/request-publishing-access)

Branch changes that affect the provider payload use the existing Wallet queue. Apple queues refreshed passes, and Google republishes coordinates once per merchant class. Branch and merchant activation alter the location projection. Apple omits locations from inactive customers' passes. The same pass serial and Google object ID are preserved. The status endpoint exposes selected branches and queue state. Apple device receipt remains unknown.

Owners use `GET /api/v1/my/marketing/policy` and `GET` or `POST /api/v1/my/marketing/campaigns` to view policy or list and create campaigns. Under `/campaigns/{campaign_id}`, `GET` returns details and `PUT` edits a draft or a campaign that has yet to start. `GET /preview` estimates the active audience and provider eligibility, `POST /submit` accepts an idempotency key and optional future timestamp with an offset, `POST /cancel` cancels before execution, and `GET /recipients` lists outcomes. Super Admins can review campaign and recipient history under `/api/v1/merchants/{merchant_id}/marketing/campaigns` and can manage merchant policy with `GET` and `PATCH` under `/marketing/policy` on that merchant. Campaign execution stays with the merchant owner.

Target all active customers, active customers registered at one branch, or a deduplicated list of customers in the merchant. The worker freezes the active audience at execution and serializes starts per merchant. Immediate and scheduled campaigns use the same allowance of three starts per `Asia/Hebron` calendar day by default. Pre-execution cancellation leaves the allowance available. A campaign that starts consumes one allowance even if the audience is empty or every operation is skipped. Regular pass updates and proximity do not consume it. The worker must run using the existing `wallet` Compose profile for scheduled campaigns and reporting, including when both providers are disabled.

Enrollment offers separate, unchecked, merchant-specific promotional consent. The stored record retains the initial choice, language, `promotional-v1` wording version, and timestamps. Existing and manually registered customers without a consent record are opted out. Customers can withdraw from their browser card. Campaign materialization, claiming, and dispatch check current consent. Withdrawal and dispatch share a bounded lock so a successful withdrawal prevents later dispatch; an earlier provider request may already be in flight. Google promotional dispatch also requires `GOOGLE_PROMOTIONAL_DELIVERY_ENABLED=true`, the merchant's enabled campaign policy, valid coverage, an active authorized creator, and current provider eligibility. Leave the setting off pending Merchant Owner end-to-end acceptance. A pending or ambiguous write can be reconciled with a provider read using the campaign message ID. [Google Wallet notification limits](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications) · [Google Wallet acceptable use policy](https://payments.developers.google.com/terms/aup)

For a controlled real-device check, save the same test customer's card on iPhone and Android, enable the Wallet permissions each device requires, and approach a selected branch and an omitted branch. Change one selected branch's coordinates and Apple relevance text, verify synchronization, then disable the branch and observe the next device refresh. Record provider and device observations separately. For notification acceptance, use explicitly authorized test accounts and installed cards. Test while each phone is locked and unlocked with Wallet notifications enabled and disabled. Record card refresh, visible alert, sound and screen wake separately. For Google, also verify a consented campaign and a selected-customer message, and repeat with consent withdrawn. Use the provider consoles to confirm deployment eligibility before enabling live delivery.

### Automatic birthdays and provider verification

Use **Marketing → Birthdays** to configure an Arabic and English greeting, Apple or Google or both, and a local Asia/Hebron send time, either on the birthday or up to 366 days ahead. The existing Wallet Worker schedules eligible greetings. Each customer and calendar occurrence has a durable delivery identity. February 29 matches that date in leap years. The worker respects merchant and branch coverage, owner status, opt-out, and the campaign allowance. Recipient processing checks the existing Apple registration or the saved Google object and approved class before dispatch.

| Capability | Apple Wallet | Google Wallet |
| --- | --- | --- |
| Essential updates | APNs signals the device to retrieve the signed pass. Points and stamps use the native balance field. | The worker patches the existing object. Its class and object identifiers remain stable. |
| Optional balance alert | PassKit uses a genuine balance field `changeMessage` when the Apple balance switch is enabled. | The worker requests `notifyOnUpdate` for a changed balance on an active saved object when the Google balance switch is enabled. |
| Marketing and birthdays | Localized loyalty content is included in the signed pass and delivered using the existing APNs update queue. `APPLE_PROMOTIONAL_DELIVERY_ENABLED` defaults to false. | Eligible saved objects receive `TEXT_AND_NOTIFY` through the consent and quota checks. `GOOGLE_PROMOTIONAL_DELIVERY_ENABLED` defaults to false. |
| Nearby | Pass locations use Apple’s relevance and notification settings. | Merchant locations use Google’s proximity behavior and the device’s location permissions. |

In **Marketing → Notifications**, owners can enable automatic reward-eligibility alerts. One earning transaction sends one consolidated update per eligible provider when the transaction crosses one or more active reward thresholds. Eligibility uses the earning branch's balance when cross-branch redemption is disabled. The worker rechecks eligibility, provider availability, and consent, and logs the outcomes alongside campaigns. These alerts do not use the manual campaign allowance. Google’s saved-card limits still apply. Essential balance synchronization continues when promotional delivery is disabled.

In **Loyalty Card → Proximity**, select a branch and configure Apple and Google independently using the existing branch coordinates. Apple can use an Arabic and English relevance message. Google uses its own nearby behavior. Migration `0023_wallet_promotion_channels` preserves prior shared proximity choices for both providers and the historical Google campaign outcomes.

Provider acceptance and an observed device registration are separate from seeing a notification, hearing a sound, or waking a screen. Verify those effects on authorized physical devices with the relevant Wallet and OS settings. For each provider check adding and reinstalling a pass, earning and redeeming both units, update without reinstalling, crossing a real participating branch location, and the behavior with device notifications or promotional consent off. Confirm the Google class and publishing status for the test object. Preserve existing cards in their original classes, including when a separately reviewed branch class is configured for new cards. Use an authorized consenting test recipient for campaigns and birthday acceptance. [Apple Wallet updates](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes) · [Google Wallet push notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications) · [Google loyalty objects](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject)

For physical camera acceptance, use a covered test branch and a test customer on each supported device. Check permission denial and retry, use the camera to read the branch registration QR and then the customer card QR in the shared staff screen, and hold the same code in view to verify a single selection. Confirm that a formatted phone number identifies the same customer and that switching away from scanning or closing the dialog stops the camera track. Record device, OS, browser, consent, and observed results. Keep signed links and customer identifiers out of the report.

## Super Admin dashboard

`/admin` uses date-filtered analytics and independent operational snapshots. Reporting days and comparisons use `Asia/Hebron`, with inclusive calendar dates and exclusive timestamp boundaries. Today and other partial periods compare through the equivalent time in the previous period. Custom ranges are capped at 366 calendar days. Chart buckets adapt to the selected period, and accessible tables expose exact amounts and point counts.

Collected revenue uses positive immutable USD payment allocations dated by `paid_at`. A batch contributes the sum of its allocations and counts as one payment. The average divides revenue by that payment count. Plan breakdowns use the recorded subscription plan. Current branch status and cumulative renewal reminders use live branch entitlement, including uninterrupted future prepaid coverage. Administrative enablement is a separate measure.

Loyalty activity counts effective ledger earnings and redemptions. Zero-point earnings count as visits. Reversed activity and recorded reversals are reported separately. Current point balances are a snapshot of the customer records and use loyalty units. Wallet and campaign status come from their existing monitoring endpoints. A completed Wallet job or provider-accepted message is an operational observation. Device acceptance requires observation on the device.

## Branch subscriptions

The Super Admin workspace includes `/admin/subscriptions`, `/admin/settings/pricing`, `/admin/payments`, and the Subscription tab under each merchant. Each branch has its own workspace, payment history and subscription history. Expiration groups are cumulative and use the branch's current period in `Asia/Hebron`. Payment summaries apply the history filters across all matching pages.

Pricing writes can carry `expected_updated_at` for optimistic concurrency. Grant each trial to one eligible branch. A trial extension can carry the preview’s `expected_expires_at`. Historical shared trials retain their recorded dates. New branches start uncovered and qualify for independent trial or paid coverage. Branch creation succeeds independently of a later checkout.

Paid confirmation accepts a calendar payment date or a timezone-aware timestamp. The calendar date is interpreted in `Asia/Hebron`. Recording identity and timestamp come from the server. Payment and coverage dates are independent. An ambiguous browser confirmation can retry the identical payload and idempotency key.

Individual and combined receipts use the payment or batch UUID as their stable identifier. Payment-time merchant and branch names and coverage dates live in each immutable payment snapshot. Historical payment amounts and receipt URLs are unchanged. Current merchant names are labeled when used for an older receipt. PDFs render on demand using the local ETA logo, IBM Plex Sans Arabic fonts and Pillow RAQM with FriBidi. The A4 pages use 200 dpi print images. Server settings for the company name, website, email and phone are documented in `.env.example`.

The Python dependency audit flags Pillow 13.0.0 for CVE-2026-137940. Merchant and reward uploads are decoded through the PNG/JPEG allowlist and re-encoded as PNG. Wallet image processing uses PNG assets and receipts use local assets. These paths decode, convert, resize or draw images. The QR dependency references ImageMath in its optional styled color masks. The enrollment QR uses the plain PNG factory and leaves those modules unloaded. A regression test verifies TIFF rejection even when the upload claims to be PNG. Pillow remains required for logos, Wallet passes, receipts and PNG QR codes. The upstream advisory identifies 13.1.0 as the fix. The latest stable PyPI release at verification was 13.0.0. [Pillow advisory](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9) · [Published versions](https://pypi.org/project/pillow/#history)

Super Admins confirm manual cash or bank-transfer payments in USD. The six-month plan starts at $250 and adds $150 per additional branch. The annual plan starts at $400 and adds $200 per additional branch. Automatic pricing initially covers up to five branches. Above the configured limit, the admin enters an agreed amount. Admins can also override an available automatic price. Payment history preserves the calculated price, actual amount, and pricing settings used at confirmation. Only a positive difference from a calculated price is reported as a discount.

A branch starts `INACTIVE` until an admin starts its trial or confirms its first paid period. Trials default to 14 local days and create no payment. The admin may choose a different duration or extend an eligible current trial. Paid coverage starts after current trial coverage or contiguous prepaid coverage. An expired or uncovered branch starts at confirmation if the full term fits before any subsequent prepaid coverage. PostgreSQL enforces non-overlapping half-open intervals `[starts_at, expires_at)` per branch. Calendar months and reminder days use `Asia/Hebron`.

Each new paid period uses its applicable full-period price. A bulk payment can include 2–20 branches under one merchant. A batch confirmation records all branch periods and payment allocations together or rolls the entire transaction back. Reporting sums individual allocations once. Administrative branch deactivation preserves coverage, payment history and expiry. Reactivating a covered branch requires no new payment.

### API contracts

All paths below are relative to `/api/v1`. Write requests use the existing cookie and trusted-origin protections. Display financial response strings as USD and submit amounts as decimal strings. A ten-minute price quote binds the administrator, applicable pricing settings, operation, and coverage. Confirm with the same operation fields plus `payment.quote`, `payment.quoted_at`, `payment.idempotency_key`, `payment.method`, `payment.amount`, `payment.paid_at`, and optional notes. Use a new key for a changed confirmation. `STALE_PRICE_QUOTE` requests a fresh preview, and `CUSTOM_PRICE_REQUIRED` requires an explicit agreed price. Confirmation returns the period and recorded payment atomically.

| Access | Endpoints |
|---|---|
| Super Admin settings and pricing | `GET` and `PATCH /subscriptions/settings`. `POST /subscriptions/price-preview` quotes the first branch of a new merchant. `POST /merchants` accepts optional `subscription` with `kind: TRIAL` or `kind: PAID`. |
| Super Admin merchant operations | Under `/merchants/{merchant_id}/subscription`, use `GET /branches/{branch_id}`, `POST /trial`, `POST /trial/extension`, and `POST /purchase/preview` plus `POST /purchase` for a single branch. `POST /purchase/batch/preview` and `POST /purchase/batch` handle independent branches atomically. The old prorated upgrade endpoints return 410. |
| Super Admin reporting | `GET /subscriptions/branches` and `/subscriptions/branches/summary` support branch filters. `/subscriptions/periods`, `/subscriptions/payments`, and `/subscriptions/payments/summary` accept branch filters. Use `/subscriptions/payments/{id}/receipt` or `/subscriptions/batches/{id}/receipt` to download receipts. Date filters are inclusive local calendar dates. |
| Merchant Owner | `GET /my/subscription` returns status, current or last period, covered branches, contiguous purchased coverage end, remaining days and the applicable 30, 14, 7, 3, 1-day or expired reminder. `GET /my/subscription/periods`, `/my/subscription/periods/{id}`, `/my/subscription/payments`, and `/my/subscription/payments/{id}` provide tenant-scoped history. |

A quote uses the configured additional-branch rate when another enabled branch of the same merchant has confirmed current paid coverage or a confirmed paid period beginning at the end of that branch’s active trial. A branch cannot qualify its own quote. Trial-only, expired, disabled and unrelated future coverage do not qualify. Preview and confirmation both apply this rule, including every line in a batch. The provisioning order continues to determine the configured automatic-pricing limit. Earlier periods and payments retain their recorded allocations, dates and amounts.

The Merchant Owner workspace uses the existing authenticated shell at `/merchant`. Its branch selector carries a `branch` query parameter between workspace pages. The server scopes dashboard, employee, branch and subscription requests to the signed-in merchant. The dashboard counts customers by registration branch and transactions by the branch that recorded them. Reversals count as transactions and are excluded from effective points earned or redeemed. A current trial or paid branch can use the dashboard's registration, card lookup, earning and redemption flow. These operations continue to check coverage on the server. Camera scanning requires browser permission and processes frames locally. The same lookup also accepts a card code entered by hand or via a connected scanner.

- **Loyalty rules** support purchase amounts, visits, manual awards and staff-entered qualifying quantities. All modes award the same points and honor the current minimum and cap. Quantities record staff input without product or POS verification. Changing the rules applies to later awards and preserves existing balances and immutable ledger entries.
- **Rewards** at `/merchant/rewards` use the merchant catalog. Table and card views share the URL filters, sorting and server pagination. Select a covered branch before redeeming. The Rewards tab of Analytics applies the period and branch to effective redemptions and keeps catalog availability current.
- **Loyalty Card** at `/merchant/card` contains Card Design, Apple Wallet and Google Wallet. A branch inherits the merchant design until customized. Saving a branch design queues Apple updates for cards registered at that branch. New Google cards at a customized branch use its own class after Google approval. Existing objects retain their assigned classes and IDs. Apple supports text and label colors, while Google controls those colors.
- **Wallet status and retries** distinguish a recorded card, provider observation and a processed job. Merchant Owners can retry eligible failed Google jobs for their active, covered branches. The API verifies scope and queues one replacement under the same merchant lock and worker rules as platform retries. Merchant-wide Google class failures remain in platform monitoring.
- **Browser cards** use the existing proof cookie to show the registration-branch design and active rewards. Progress reflects the amount usable at that branch under the current cross-branch redemption policy. Only authorized staff can redeem.

Revisions `0017_quantity_earning` and `0018_branch_wallet_designs` retain existing ledger entries and backfill existing Google objects to their original merchant classes. Apply `deploy/runtime-grants.sql` after migrating a least-privilege database. The downgrades reject removal of saved quantity rules or history and customized designs or Google branch classes. PostgreSQL keeps the unused quantity enum label on an otherwise safe downgrade.

Customers, Loyalty Program, Transactions and Analytics have dedicated owner pages under `/merchant`. Customer search and sorting are server-side. The list filters by registration branch and local calendar date. Branch customer analytics also count customers with activity at the branch. Activity uses the existing 30-day visit rule. Branch balances retain their original attribution. Redemption previews apply the current cross-branch policy on the server.

The registration QR is the PNG returned by the existing branch registration endpoint. The dashboard, Customers and Branch Details share the presentation. Customer Details and the list share one recovery form. Staff confirm identity before creating a link and share it privately with the verified customer. The public recovery endpoint enforces expiration, one-time use and coverage.

`GET /my/customers/{customer_id}?include_history=false` avoids loading both history pages when showing identity and balances. Filtered transaction history uses `GET /my/loyalty/transactions`. Owner views request customer, branch and staff labels and can request an aggregate across the filtered ledger. Effective earned and redeemed points exclude reversed entries. Net movement sums signed ledger entries including reversals. Calendar filtering uses Asia/Hebron and includes the full end date.

`/merchant/settings` contains Account Settings, Merchant Settings and Appearance. The selected tab is stored in the URL. Legacy owner account and appearance URLs redirect to the corresponding settings tab. Loyalty Program settings remain separate.

Owners can edit profile details and normalized logos, manage branch details, and manage employee branch assignments and permissions. Employee transfers preserve historical transaction branch IDs. Subscription coverage and payment history remain available for expired branches. The remaining Merchant navigation labels identify future modules. See the [authorization matrix](LoyaltySaaSAPI/docs/authorization.md) for the API boundaries.

Operational requests return HTTP 403 with `detail.code` set to `SUBSCRIPTION_REQUIRED`, `SUBSCRIPTION_EXPIRED`, or `BRANCH_NOT_COVERED` when applicable. Owners retain previously authorized reads and account access. Employee sessions require coverage for their assigned branch. Operational writes, public enrollment and recovery, Wallet issuance, and marketing require current coverage. Existing administrative deactivation and role restrictions continue to apply independently.

#### Employee workspace

`/employee` displays the signed-in employee’s assigned branch, permitted operations and personal daily activity. `/employee/settings` offers Account and Appearance. Employees can update their full name or verified email and manage their own password and preferences. Username and branch assignment are controlled by authorized administrators. Both merchant and employee workspaces use `/service` under their role prefix for QR identification and authorized customer service. The API enforces permissions, branch coverage and the merchant’s cross-branch redemption setting at confirmation.

## Wallet transitions and deployment

The Wallet Management and Marketing Management screens report provider observations, jobs, campaigns and branch proximity settings. Public enrollment and recovery lead to the existing provider issuance contracts. See the production Wallet runbook for provider configuration, host integration, and live verification. [Wallet production runbook](deploy/wallet-production.md)

Run the existing `wallet` Compose profile for subscription transition processing, including when the providers are disabled. Authorization enforces expiry on each protected request. The worker claims indexed due expirations and queues refreshes through the existing Wallet queue. Existing Apple registrations and pass downloads remain available to synchronize restricted cards. Google updates shared class locations and avoids creating a missing resource for an expired merchant. Renewals restore permitted locations without changing Wallet identities or reviving campaigns interrupted by a subscription gap. Cached device locations may remain visible until the provider and device refresh. Live marketing stays blocked. [Apple pass updates](https://developer.apple.com/documentation/walletpasses/distributing-and-updating-a-pass), [Google nearby notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications)

Task 09 exposed the Apple Wallet token-encryption key in a one-off configuration inspection that mistook trailing Base64 padding for an empty value. Use quiet Compose validation and report only known nonsecret metadata or explicit health checks. The app stores pass authentication tokens encrypted with the configured Fernet key, so replacing the key alone would prevent existing ciphertext from being decrypted. Before a rotation, verify row counts and decryption success counts in the intended database without printing credentials or tokens. With approval and a tested backup, pause Wallet writers, re-encrypt the existing token values under a replacement key while preserving their plaintext and serial bindings, verify decryption in place without logging values, and switch every Wallet process to the new key together. Keep the key and persistent data unchanged until that procedure is approved. [Fernet key rotation](https://cryptography.io/en/latest/fernet/#cryptography.fernet.MultiFernet)

## Dashboard analytics

Analytics exposes compact overviews with independent detail reports under `/api/v1/analytics`. All routes use `GET` with the existing authenticated session.

| Access | Paths and data |
|---|---|
| Super Admin | `/admin/overview` for platform growth, current subscription status, revenue and loyalty. `/admin/merchants` for paginated merchant, subscription and financial detail with trends. `/admin/wallet` for provider and queue state. `/admin/recent` for bounded merchant and subscription activity. The existing subscription endpoints provide full payment and coverage history. |
| Merchant Owner | `/merchant/overview` for customer counts, purchases, visits, points, redemptions and subscription coverage. `/merchant/customers`, `/merchant/branches`, `/merchant/employees`, `/merchant/loyalty`, `/merchant/wallet`, `/merchant/marketing` and `/merchant/recent` load detail independently. `/merchant/leaderboard` ranks employees across the tenant or at a selected branch. |
| Employee | `/employee/overview` shows permitted personal counts and recent activity in the assigned branch. `/employee/leaderboard` shows only display names, ranks, counts and self indicators in that branch. |

Report dates use local `Asia/Hebron` days and UTC query intervals with an inclusive start and exclusive end. `preset` defaults to `LAST_30_DAYS`. Options include `TODAY`, `YESTERDAY`, `LAST_7_DAYS`, `LAST_30_DAYS`, `THIS_MONTH`, `LAST_MONTH`, `LAST_3_MONTHS`, `LAST_6_MONTHS`, `THIS_YEAR`, `LAST_YEAR`, `ALL_TIME` and `CUSTOM_RANGE`. Rolling day presets include today. Rolling month presets include the current month to date and the preceding two or five full months. Custom dates include both entered calendar dates. Reports stop at the request time and compare against the equivalent preceding calendar window, using its elapsed portion for an incomplete period and clamping at month-end when required. All-time comparisons and percentage changes from a zero baseline are unavailable.

Supported parameters depend on the report. Owners can select a branch for operational reports and an employee for employee detail. Super Admins can scope reports by merchant or current subscription status where applicable. Use `page` and `page_size` for detailed lists, with up to 100 items per page. Currency is required when ranking by spending or purchases. Chart granularity adjusts to the date span. Series return populated buckets, cap at 120 entries and report truncation. All-time charts show the latest populated monthly buckets. Recent lists and leaderboards return at most 25 results. Each API process handles one customer lifecycle report at a time. Waiting reports hold no database connection. The eight-second report timeout includes this wait and returns HTTP 503 with `ANALYTICS_TIMEOUT`.

- An effective recorded visit is an earning with no linked reversal, including eligible zero-point earnings. A reversal removes the original activity from historical totals even if recorded later. Purchases count eligible earnings with recorded amounts and use stored currencies. Average purchase divides by eligible receipts. Average recorded spending divides by distinct purchasing customers in the same currency. There is no exchange conversion. Recorded activity covers loyalty transactions, so complete physical visit and sales totals are unavailable.
- Registration uses the original registration branch. Visits, redemptions and reversals use the execution branch and recorded actor. Cross-branch funding counts as one redemption. Outstanding points use current customer or branch balances. Historical reports retain activity from inactive entities. Reward breakdowns use the latest effective redemption snapshot within the selected range.
- Engaged customers visited during the period. Returning customers visited during and before it. Repeat rate is customers with at least two period visits divided by those with at least one. Average visits uses that same denominator. Current visit activity uses the most recent effective visit as of the report time. Up to 30 days is active, 31–60 is at risk, over 60 is inactive, and customers with no visits have their own category. Administrative customer status is separate. Cohort-based customer retention is unavailable.
- Leaderboards count either effective visits or manual registrations with a reliable employee audit record. Public self-enrollment carries no employee credit. Scores tie at the same rank, ordered by display name and stable ID. Employees can see their own rank outside the requested top results. Employee access still requires current coverage for the assigned branch and follows existing personal permissions. Owners retain authorized historical reads after expiry.
- Platform revenue and valid discounts use confirmed USD subscription payments and their recorded prices. Average revenue per paying merchant divides selected-period revenue by distinct paying merchants. On-time renewal uses paid periods that expired in the selected range before the request cutoff. A paid successor must start at the exact expiry to count. Current subscription status and upcoming expiration are evaluated as of the request. The platform customer count is merchant customer records, so a person enrolled at two merchants can appear twice.
- Wallet totals track records, distinct associated customers, Apple device registrations and stored Google object, save-link and synchronization states. Installations, saves and device delivery are unavailable. The queue shows pending, processing, failed and overdue work. Worker health is unknown without a heartbeat. Marketing groups campaigns by creation date and distinguishes recipients, distinct customers and recorded provider outcomes. Live delivery remains blocked. Opens, reads and conversions are unavailable.

## Frontend API handoff

The administrative frontend shares `/login` and routes verified accounts to `/admin`, `/merchant`, or `/employee`. Employees can read the display names of their assigned merchant and branch through `GET /api/v1/my/merchant/branding` and the merchant PNG through `GET /api/v1/my/merchant/branding/logo`. FastAPI checks the current employee session, active branch, and subscription coverage. Both routes derive their scope from the session. [Frontend workspace and route guards](LoyaltySaaSUI/README.md#administrative-routes-and-guards)

### Arabic and English business content

Send the explicit language keys in JSON. Each limit applies independently to the trimmed Unicode value, measured in code points. The API accepts Arabic, English, and Unicode punctuation without a script-specific rule.

| Resource | Required pair | Optional pair | Maximum length per language |
|---|---|---|---|
| Merchant and nested merchant creation | `name_ar` / `name_en`, `business_type_ar` / `business_type_en` | `description_ar` / `description_en` | Name 200, business type 120, description 4,000 |
| Branch and `first_branch` | `name_ar` / `name_en`, `address_ar` / `address_en` | `proximity_message_ar` / `proximity_message_en` | Name 200, address 2,000, proximity message 1,000 |
| Reward | `name_ar` / `name_en` | `description_ar` / `description_en` | Name 200, description 4,000 |
| Wallet card design | `card_title_ar` / `card_title_en` when editing a title | | Title 80 |
| Marketing campaign create and replace | `title_ar` / `title_en`, `message_ar` / `message_en` | | Title 80, message 500 |

Required values have a minimum length of one after trimming. Optional pairs may both be omitted or supplied with nonblank values. To clear an optional pair in a PATCH, send both keys with `null`. Whitespace-only optional values are treated as `null`. A PATCH may change one language if its counterpart is already stored. Send both on the first translation of any legacy text. Campaign PUT requires the full bilingual body. Address, description, and campaign message allow tabs and line breaks. The other fields reject ASCII control characters, including DEL. Validation failures use HTTP 422 with field locations and a request ID. Incomplete pairs use the field error type `translation_required`.

Reads include the nullable language fields. The original unsuffixed fields remain response-only and contain the English value after a pair is saved. Legacy rows preserve their original text with both language fields set to `null`. Show that saved text as legacy content and request both translations when editing it. Render stored text as text in the browser. Keep UI labels and enum display strings in frontend i18n. Personal names and administrative notes use their existing fields.

The existing merchant, branch, reward, and campaign list searches match Arabic, English, and saved legacy text. Merchant lists also keep slug search and allow exact business type filtering on any of the three stored forms. Subscription searches that match merchant names use all three forms. Send `sort_by=name&sort_language=ar` or `en` on merchant, branch, reward, platform subscription merchant, and admin merchant analytics lists. Campaigns use `sort_by=title` with the same language parameter. An explicit language sorts the stored values using PostgreSQL collation and places untranslated rows last. Existing ordering applies when the language is omitted. Lists retain server-side filters, counts, and pagination.

Public enrollment and rewards, staff reward eligibility and redemption snapshots, subscription coverage and merchant revenue, proximity status, and analytics rows with merchant, branch, or reward names also return the relevant language fields. Reward ranking reads the latest applicable redemption snapshot. Employee and customer names remain personal names.

New Wallet text uses English as the base. Apple passes include Arabic and English resources for the card title and merchant name and description fields. Apple proximity strings use the English value where available. Google classes carry localized issuer names, card titles, and merchant descriptions, and Google proximity uses coordinates. Google campaign payloads can carry both languages through the existing delivery gate. Both providers remain disabled in this task and live marketing remains blocked. [Apple pass localization](https://developer.apple.com/documentation/walletpasses/creating-the-source-for-a-pass?changes=_4) · [Google LoyaltyClass](https://developers.google.com/wallet/reference/rest/v1/loyaltyclass) · [Google text modules](https://developers.google.com/wallet/reference/rest/v1/TextModuleData) · [Google messages](https://developers.google.com/wallet/reference/rest/v1/Message)

Use the development OpenAPI document for request parameters, schemas and response types. The [authorization matrix](LoyaltySaaSAPI/docs/authorization.md) lists the role, employee grant, ownership, branch and coverage rules for every registered operation. The backend validates these on every protected request. The user interface can use the same information to display relevant actions.

| Workflow | API entry points |
|---|---|
| Session and identity | `POST /api/v1/auth/login` sets HttpOnly cookies. `GET /api/v1/auth/me` returns the current role, merchant, branch and effective grants. `POST /api/v1/auth/refresh` rotates the session's refresh token without extending its lifetime. `POST /api/v1/auth/logout` clears the current session and `POST /api/v1/auth/logout-all` revokes all sessions. |
| Super Admin | Start with `/api/v1/merchants`, `/api/v1/merchant-owners`, `/api/v1/subscriptions` and `/api/v1/analytics/admin`. Merchant detail links to branch administration, subscription changes, marketing policy, payments and authorized support. |
| Merchant Owner | Start with `/api/v1/my/merchant`, `/api/v1/my/branches`, `/api/v1/my/employees` and `/api/v1/my/subscription`. Use the customer, reward, loyalty, Wallet and campaign routes under `/api/v1/my`. Load `/api/v1/analytics/merchant/overview` independently from reports. |
| Employee | Use the branch in the identity response and `/api/v1/my/branches/{branch_id}` with `branch.read`. Use authorized merchant customer operations and branch-scoped previews, earning, redemption, history and reversal. Load personal performance and leaderboard under `/api/v1/analytics/employee`. |
| Public customer | Verify branch enrollment and submit under `/api/v1/public/customers`. Recovery consumes the issued one-time token. Wallet issuance uses the resulting HttpOnly customer proof with a merchant slug. The capabilities endpoint reports enabled Wallet providers without calling them. |

Send browser requests with credentials, keep tokens in cookies, and serialize concurrent refresh requests. On a protected-request 401, attempt one refresh. Failed refresh returns the browser to login. Clear user-scoped cache entries when identity changes and on logout. A 403 indicates a role, permission, origin or coverage restriction. It should stop automatic refresh. Retry a mutation only when its contract permits replay with the original idempotency key and payload.

Lists accept the filters in OpenAPI, with bounded `page` and `page_size`, stable sort fields and empty results returned as HTTP 200. Search varies by workflow and covers customer name or phone, merchant and branch names, employee names or usernames, and reward names. Loyalty customer lookup uses an exact code. Subscription periods and payments support exact UUID matches in `search` alongside their text filters. Debounce search, retain filters in the URL and cancel superseded requests. All amounts use decimal strings. Point values beyond JavaScript's safe integer range use decimal strings. Keep those strings exact when confirming earning previews or submitting reward costs.

### Error contract

Errors under `/api/v1` have `code`, `message`, `request_id` and the compatibility field `detail`. Validation can include `field_errors` with `field`, `code` and `message`. The request identifier also appears in `X-Request-ID`. Apple Web Service errors retain protocol-specific statuses and empty bodies.

| Status | Common code and frontend behavior |
|---|---|
| 400 / 422 | `BAD_REQUEST` or `VALIDATION_ERROR`. Show safe messages and map `field_errors` to form controls. |
| 401 | `AUTHENTICATION_REQUIRED` or `INVALID_CREDENTIALS`. Handle authentication and expired sessions as described above. |
| 403 | `INSUFFICIENT_PERMISSIONS`, `SUBSCRIPTION_REQUIRED`, `SUBSCRIPTION_EXPIRED`, or `BRANCH_NOT_COVERED`. Show access or coverage state. |
| 404 / 405 | `RESOURCE_NOT_FOUND`, `PROVIDER_DISABLED` or `METHOD_NOT_ALLOWED`. A 405 includes `Allow`. |
| 409 | `STALE_PREVIEW` requests a fresh preview. `INSUFFICIENT_POINTS`, `IDEMPOTENCY_CONFLICT`, `TRANSACTION_ALREADY_REVERSED` and subscription-specific codes describe actionable conflicts. |
| 413 / 415 | `CONTENT_TOO_LARGE` or `UNSUPPORTED_MEDIA_TYPE`. Refer to the route's upload or content contract. |
| 429 / 503 | `RATE_LIMIT_EXCEEDED`, `SERVICE_UNAVAILABLE`, `ANALYTICS_BUSY`, `ANALYTICS_TIMEOUT` or the existing provider code. Honor `Retry-After` when present. |
| 500 | `INTERNAL_SERVER_ERROR`. Display a temporary failure and include the request ID in a support report. |

The customer lifecycle report has one active slot per API process, with up to eight running or queued requests globally and four per tenant. Waiting holds no database connection. Its eight-second budget includes queueing. A full queue returns `503 ANALYTICS_BUSY` with `Retry-After`.

## Migrations

Development runs `alembic upgrade head` before Uvicorn. Production uses a separate migration service. Revision `0002_administrative_identity` renames `admins` to `users`, adapts `auth_sessions` to UUID keys, and adds `roles`, `permissions`, and `user_permissions`. The database enforces case-insensitive username and email uniqueness, role and account foreign keys, unique refresh digests, and a composite permission-grant key. The session stores the current refresh hash, a rotation generation, and the last login or refresh time.

```sh
docker compose exec -T api python -m alembic current
docker compose exec -T api python -m alembic check
docker compose exec -T api python -m alembic upgrade head
```

An empty Task 01 schema upgrades automatically. A populated Task 01 schema requires a reviewed JSON object mapping each legacy integer administrator ID to its verified full name. Supplying this mapping explicitly confirms that **every** listed account was already a platform administrator. Use a read-only mount outside the source tree and run Alembic with `-x legacy_platform_admin_names=/run/legacy-admins.json upgrade head` while application traffic is stopped. Keep the file private and back up the database before upgrading. If any role is ambiguous, a name is missing, or a credential is incompatible, resolve it before migration. The migration preserves supported password hashes and historical session rows, assigns linked UUIDs, and revokes pre-upgrade sessions because their tokens use the old identifiers. An unversioned legacy schema still requires manual review. The Task 02 downgrade refuses populated identity or permission tables.

Revision `0003_merchant_tenancy` adds `merchants`, `branches`, and tenant columns on `users`. PostgreSQL enforces role-specific tenant scope, unique merchant slugs, one owner at most per merchant, and a composite employee foreign key that requires the branch and merchant to match. Merchant creation ensures every provisioned merchant has an owner and a first branch. The migration seeds `branch.read` and preserves existing platform accounts and sessions. It stops before modifying a Task 02 database containing unassigned owners or employees. Such a database needs a separately reviewed migration with verified real assignments. The Task 03 downgrade refuses populated tenant data.

Revision `0004_customer_enrollment` adds `customers`, `customer_recovery_tokens`, and `audit_logs`; seeds the five customer permissions; and backfills stable registration codes on existing branches. PostgreSQL enforces uniqueness of `(merchant_id, phone)`, verifies the registration branch with a composite foreign key, and protects the original registration scope and code from changes. Recovery permits at most one outstanding token per customer. Indexes cover tenant customer listings, branch attribution, status, token hashes, and audit history. Downgrade is limited to databases without registration links, customer data, customer permission grants, or audit history.

Revision `0005_loyalty_points` backfills zero balances, stable customer loyalty codes, and merchant settings. PostgreSQL creates defaults for new merchants and customers. Composite foreign keys enforce branch and customer ownership and keep reversals linked to the original customer's earning. Unique constraints cover code lookup, idempotency, and reversals, with ledger indexes for tenant, branch, customer, and transaction type ordered by creation time. PostgreSQL protects existing codes and ledger rows from changes, and validates balance arithmetic and reversal provenance. This downgrade refuses databases containing customer codes, changed settings, transactions, or loyalty grants.

Revision `0006_rewards_redemption` adds `rewards`, `customer_branch_balances` and `loyalty_transaction_allocations`. It adds the cross-branch setting and extends the existing ledger with `REDEEM`, reward references and snapshots. The backfill attributes historical earnings to their earning branches and reversals to their original earning branches, irrespective of where the reversals were performed. It checks running source balances in creation timestamp and transaction UUID order and checks the total against the stored customer balance. Incompatible records abort the migration before schema changes. The error includes the count and up to 20 merchant, customer, branch or transaction identifiers for review. The migration preserves historic transactions and points. Run it with API traffic stopped and start a fresh API process after it commits, as the ledger enum and prepared statement definitions change.

Deferred database checks reconcile transaction deltas and customer totals with allocations and branch balances. Composite foreign keys enforce merchant consistency. Reward references prevent deletion once redeemed. Downgrade to `0005_loyalty_points` is allowed when there are no rewards, redemptions or reward grants and no merchant has disabled cross-branch redemption. It removes the branch projections, which can be reconstructed from the compatible historical ledger on re-upgrade.

Revision `0007_apple_wallet` adds `card_designs`, `apple_wallet_passes`, `apple_wallet_devices`, `apple_wallet_registrations`, and `wallet_update_jobs`. Designs are initialized for existing and new merchants. Passes are created on first authorized request. Composite foreign keys keep passes and jobs within their merchant, with globally unique serials and device identifiers. Partial indexes support due work and public rewards. Downgrade on disposable databases removes default designs and refuses to discard pass, custom design, or merchant revocation data.

Revision `0008_google_wallet` adds `google_wallet_classes` and `google_wallet_objects` and extends `wallet_update_jobs` with two constrained Google targets. A job references exactly one Apple or Google resource. Migration preserves existing Apple identities and jobs and makes no external calls. A disposable database can downgrade when it has no Google identities.

Revision `0009_wallet_marketing` adds two merchant policy fields, `marketing_campaigns`, and `marketing_campaign_recipients`. It reuses existing branch proximity columns, broadens branch proximity validation to permit a generated message, and queues existing configured locations through the existing Wallet tables. Campaigns and recipients have tenant-scoped references and indexes for history and work claims. Downgrade refuses campaign data, changed policies, or enabled proximity settings that are incompatible with the previous schema.

Revision `0019_marketing_audience` adds an optional campaign name and a validated audience filter document. Existing campaigns and recipient history keep their identifiers and behavior. Downgrade rejects campaigns that use either new field so it cannot discard saved targeting rules.

Revision `0012_bilingual_content` adds nullable Arabic and English column pairs after `0011_analytics_indexes`. Existing rows and historical snapshots retain their stored text. The API requires both values for new required text and enforces each edited pair against the row under lock. PostgreSQL checks that persisted pairs have two nonblank values within their limits and that the compatibility value equals English. Saving translated merchant or card branding uses the existing Wallet queues. Existing identifiers and provider registrations are preserved. Downgrade succeeds while all added columns are empty and refuses to discard any saved translations.

Revision `0010_subscriptions` seeds global pricing in `subscription_settings` and adds `subscriptions`, `subscription_payments`, and the tenant-scoped `subscription_branches` association. The PostgreSQL `btree_gist` exclusion constraint prevents overlapping merchant periods. A nullable processed timestamp marks Wallet expiration work without storing effective status. Existing merchants start inactive and existing records are preserved. The migration queues necessary Wallet updates without contacting either provider. Downgrade refuses subscription history or changed settings. Apply through the existing Alembic workflow and confirm explicit coverage for merchants before resuming their operations.

Revision `0011_analytics_indexes` adds ledger indexes on `created_at` for platform date ranges and `(merchant_id, actor_user_id, created_at)` for employee reports. Both build concurrently. The migration can retry an interrupted index build. Index removal runs in the downgrade transaction so earlier rollback guards can still abort the whole downgrade. The revision introduces no tables or historical data backfill.

Revision `0016_customer_enrollment` adds a nullable birth date and a merchant-scoped consent table. Existing birth dates stay unset and existing customers are opted out. Apply the migration and replay `deploy/runtime-grants.sql` through the existing deployment sequence. Back up the database before the upgrade. Once a birth date or consent is recorded, the migration refuses to downgrade and discard it.

## Tests

```sh
docker compose exec -T api python -m pip check
docker compose exec -T api python -m pytest -q
```

The default run skips the real-service tests. For those tests, start a disposable Compose project with its own volumes and free loopback ports. Use a separate, ignored dotenv file with throwaway credentials, set `LOYALTYSAAS_DEV_ENV_FILE` to that file, and pass the same file to `--env-file`. The test configuration can set `API_HOST_PORT`, `UI_HOST_PORT`, `POSTGRES_HOST_PORT`, and `ADMINER_HOST_PORT` to free ports. Set `PUBLIC_BASE_URL` and `CORS_ORIGINS` to the corresponding UI origin.

```sh
docker compose -p loyaltysaas-tests --env-file .env.test up -d --build --wait api
docker compose -p loyaltysaas-tests --env-file .env.test exec -T -e APP_ENV=test -e LOYALTYSAAS_RUN_INTEGRATION=1 api python -m pytest -q
```

Coverage can be measured in the disposable test container:

```sh
docker compose -p loyaltysaas-tests --env-file .env.test exec -T -e APP_ENV=test -e LOYALTYSAAS_RUN_INTEGRATION=1 -e COVERAGE_FILE=/tmp/loyalty-coverage api coverage run --concurrency=thread,greenlet --source=app -m pytest -q
docker compose -p loyaltysaas-tests --env-file .env.test exec -T -e COVERAGE_FILE=/tmp/loyalty-coverage api coverage report -m
docker compose -p loyaltysaas-tests --env-file .env.test down
```

Tests are grouped under `tests/core`, `tests/features/{auth,users,authorization,merchants,branches,customers,loyalty}`, `tests/cli`, and `tests/migrations`. Run `python -m pytest -q tests/features/loyalty tests/migrations/test_loyalty_points.py` in the disposable API container with integration enabled to focus on loyalty. The tests cover independent permissions, multiple tenants and branches, concurrent earnings and reversals, rollback, and migration preservation. Integration fixtures create and drop only uniquely named scratch databases, delete only their own Redis keys, and write test logos under the test container's temporary directory. They require a disposable PostgreSQL user with database creation permission. Remove the stopped project's volumes only after confirming they belong exclusively to the disposable test project.

For the Task 06 integration tests, run `python -m pytest -q tests/features/rewards tests/features/loyalty tests/migrations/test_rewards_redemption.py` inside the disposable API container with integration enabled. Use `coverage run --branch --concurrency=thread,greenlet --source=app` for statement and branch measurement. The reward tests exercise source allocation and restoration, migration rejection, stale previews and transaction races. A focused three-branch check measures API SQL statements and verifies batch writes and database aggregation.

Run the Wallet tests with `python -m pytest -q tests/features/wallet tests/migrations/test_apple_wallet.py` in the same disposable setup. They use a synthetic certificate chain and mocked APNs. Add `-s` to the focused query tests to see statement counts and the PostgreSQL job claim plan.

Add `tests/migrations/test_google_wallet_migration.py` to the same invocation for migration preservation and shared job constraints. Google tests use a synthetic service account and mocked Google responses. The application never needs the real credentials in the test suite.

Run `python -m pytest -q tests/features/marketing tests/features/wallet/test_proximity.py tests/migrations/test_wallet_marketing_migration.py` for the proximity and campaign contracts. Add `-s` to see audience, recipient-claim, campaign history and quota measurements from the synthetic PostgreSQL fixtures.

Run `python -m pytest -q tests/features/subscriptions tests/migrations/test_subscriptions_migration.py tests/features/wallet` in the disposable integration stack for subscription and Wallet regression checks. Use `-s` to display synthetic PostgreSQL query counts and timings. Wallet provider operations are mocked in the test suite.

Run `python -m pytest -q tests/features/analytics tests/migrations/test_analytics_indexes.py` in the disposable integration stack for Task 11. Add `-s` to see the in-process API benchmark, statement counts, synthetic concurrent operational workload and PostgreSQL plans with and without the new indexes. The benchmark uses a scratch database with more than 100,000 ledger rows and never contacts Wallet providers.

For the checkpoint benchmark, run the same test with `LOYALTY_CHECKPOINT_SAMPLES=100` in an isolated API container and compare against a frozen copy of the previous backend. The larger fixture contains about 20,000 customers. The mixed workload runs three all-time reports alongside authorized operational requests and local Wallet queue claims. It measures in-process API performance. Use the separate Docker HTTP health checks to verify deployment behavior.

## Production configuration

Use an ignored `.env.production` for runtime settings and an ignored `.env.migration` for migration credentials. The production Compose project defaults to `loyaltysaas-prod` and forces `APP_ENV=production`. Existing named volumes are preserved. Configure the following before deployment.

- Set `DATABASE_USER` and `DATABASE_PASSWORD` to the restricted runtime login in `.env.production`. Put `DATABASE_MIGRATION_USER` and `DATABASE_MIGRATION_PASSWORD` only in `.env.migration`. Compose interpolates the latter for PostgreSQL and the migrator. API and worker containers read only the runtime file.
- Use a unique JWT signing key, `COOKIE_SECURE=true`, and explicit HTTPS values for `PUBLIC_BASE_URL` and the CORS origins. Omit `API_DOCS_ENABLED` or set it to `false`.
- An HTTPS `VITE_API_URL` or a same-origin path such as `/api/v1`. For a same-origin path, configure the external HTTPS ingress to route `/api/v1` to the API port and the UI routes to Nginx. The shipped Nginx serves static assets and supplies CSP. Set `FORWARDED_ALLOW_IPS` only to the actual proxy addresses or CIDRs.
- Persistent storage at `/app/uploads`. A custom `UPLOAD_DIR` requires a matching writable mount for API UID/GID 10001. Keep wallet features disabled until provider implementation and read-only secret mounts are approved. Wallet credential paths refer to files inside the container.

```sh
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml config --quiet
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml up -d --wait postgres redis
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml build api
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml run --rm migrate
```

As the database owner in the dedicated application database, create the runtime login with no administrative attributes or memberships and set its password with psql's interactive `\password` prompt. Apply [runtime-grants.sql](deploy/runtime-grants.sql) with `psql -v runtime_role=loyaltysaas_runtime`, substituting the actual runtime role. Use the same name in `DATABASE_USER`. For an existing volume use its existing owner credentials for migration. Creating or changing a Compose environment variable does not change database roles on disk. Keep the current runtime stopped while switching credentials and applying grants.

```sh
docker compose --env-file .env.production --env-file .env.migration -f docker-compose.prod.yml up -d --wait
```

API and worker startup reject roles with administrative privileges, schema creation privileges, object ownership, `TRUNCATE`, or `TRIGGER` privileges. The app keeps DML grants limited to known application tables. Apply the grants after migrations that change required access. PostgreSQL and Redis stay internal, Adminer is development-only, and API and UI bind to loopback on the host.

### Backup, restoration and reconciliation

1. Quiesce API and worker writes. Take a PostgreSQL custom-format dump and a coordinated archive of the upload volume. Encrypt and retain backups and their checksums. Back up Wallet credentials and token-encryption keys through a separate, access-controlled process.
2. Restore into a disposable database and upload directory. Check Alembic revision, ownership and grants before starting the app. Reapply the runtime grants after restoring into an environment with different role names. Keep the Wallet providers disabled for a rehearsal.
3. In a read-only transaction, compare customer balances against `SUM(points_delta)` by customer and against the sum of branch balance rows. Compare each transaction delta with its allocation sum and each branch balance with the net allocated delta. Check orphaned references, subscription overlap and branch coverage counts. Compare Wallet and payment record counts and ensure each stored image reference resolves to a readable upload. Record only counts and operationally necessary record identifiers. Investigate any discrepancy before reopening writes.
4. For the previously exposed Apple token-encryption key, schedule rotation with explicit approval. Keep API and Wallet writers paused and retain a verified pre-rotation database, upload and key backup. In the isolated rehearsal, use the old key to decrypt every persisted Apple pass authentication token and use the replacement key to re-encrypt the same bytes. Verify every new ciphertext decrypts to the original token in memory and every pass serial and relationship is unchanged. Apply the corresponding transaction while the deployment is paused, then deploy the new key to all Wallet processes together. Validate existing passes using approved test devices before enabling provider traffic. For rollback, stop all Wallet writers and restore both the matching database state and its key as one operation. Keep plaintext, key values and ciphertext out of logs and reports.


### Customer phone numbers and birth dates

Customer registration, matching and assisted recovery use merchant-scoped canonical E.164 phone identities. Local entries default to Palestine (+970). Use the calling-code selector for Israel (+972), or enter a full international number prefixed by `+` or `00`. Customer search also accepts full international numbers. Identical local digits under different calling codes identify different customers. The API validates against numbering-plan metadata and existing stored identities are kept as recorded. Merchant and branch contact fields continue to accept business landlines and accept Arabic digits.

Authorized owner and employee customer details show the optional date of birth as a date-only value. Customer lists, platform support details and public Wallet responses exclude it. Editing a customer phone still revokes outstanding recovery links under the existing policy.


### Local database audit workload

Run `tests/features/analytics/test_benchmark.py` with disposable PostgreSQL and Redis. Set `LOYALTY_CHECKPOINT_SAMPLES=100` for the larger profile. It seeds ten merchants with about 20,000 customers and 115,000 transaction records. It measures SQL calls, SQL time, response bytes and end-to-end latency while three report requests run alongside financial operations. The harness uses the in-process ASGI transport and controlled Wallet fixtures.

| Operation | P50 / P95 / P99, ms | SQL statements | Median response |
| --- | --- | --- | --- |
| Identity under mixed load | 8 / 19 / 37 | 1 | 513 B |
| Customer phone search at four concurrent requests | 58 / 97 / 128 | 3 | 499 B |
| Customer detail without transaction history at four concurrent requests | 80 / 167 / 287 | 7 | 1,445 B |
| Earn preview and confirmation under mixed load | 58 / 83 / 93 | 19 | 1,139 B |
| Redemption preview and confirmation under mixed load | 63 / 106 / 137 | 25 | 1,433 B |
| Transaction history under mixed load | 39 / 53 / 67 | 4 | 25,346 B |
| Platform overview at four concurrent requests | 83 / 178 / 243 | 7 | 1,342 B |
| Merchant dashboard at four concurrent requests | 127 / 186 / 348 | 9 | 8,014 B |
| Subscription branches at four concurrent requests | 58 / 78 / 297 | 7 | 2,057 B |
| Campaign history at four concurrent requests | 49 / 86 / 339 | 7 | 1,633 B |
| Wallet job claim under mixed load | 3 / 10 / 25 | 1 | No HTTP response |

The analytics customer report used nine SQL statements for page sizes 1 and 30. All-time customer analytics took about 50 ms inside PostgreSQL in the captured plan. Candidate date and actor/date indexes reduced isolated weekly aggregate execution from 19.58 to 7.75 ms and 2.07 to 0.39 ms, respectively. Their measured sizes were 1.89 and 6.85 MB. These indexes remain experiments until write cost and representative time-window selectivity justify a migration. The existing tenant, reversal and foreign-key constraints remain in use.

On the 100,000-customer database with 10,000 customers in the measured tenant, both reactivation SQL variants selected the same ordered 500 recipients. Pre-aggregating released attempts reduced PostgreSQL buffer hits from 20,838 to 14,860 in the captured plan, but repeated application-query P50 and P99 rose from 19.74 and 26.02 ms to 103.69 and 115.80 ms. On a separate one-million-customer fixture with 100,000 customers in the measured tenant and no ledger load, the candidate reduced P50 from 168.55 to 140.51 ms and P99 from 265.04 to 161.80 ms, with the same ordered 500 recipients. The indexed per-customer history lookup remains in use because the candidate regressed on the smaller fixture with transaction history. The shared daily scheduler skips a locked merchant and can claim another due schedule without first making a separate merchant lookup.

Customer, merchant, employee, branch, ledger, reward, subscription, analytics, marketing and Wallet paths retain their response contracts. Customer and transaction lists use column projections and bound per-page enrichment. Financial write paths keep their row locks, eligibility checks and audit writes. The recorded workload recovered all checked-out database connections. These are local measurements with synthetic data and concurrent verification activity.
