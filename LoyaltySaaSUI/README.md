# LoyaltySaaS frontend

LoyaltySaaS uses one `/login` page for all administrative roles. The root directs people to sign-in or to their verified role’s workspace.

## Stack and organization

React and strict TypeScript run on Vite. The design system uses Tailwind CSS 4, shadcn/ui primitives, Radix, Lucide, and Sonner. React Router loads feature routes on demand. Axios and TanStack Query handle transport and server state. TanStack Table and Recharts are available when the first data tables and charts are added. React Hook Form and Zod handle form validation. react-i18next, Intl, and date-fns handle locale and date formatting.

| Location                                                 | Responsibility                                                                             |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `src/app`                                                | Router, providers, and error fallback                                                      |
| `src/features/auth`                                      | Session lifecycle, login, account forms, permission guards, and workspace entry            |
| `src/features/preferences`                               | Language and appearance storage, controls, and preview                                     |
| `src/features/workspace`                                 | Shared authenticated shell, navigation, branding, and route feedback                       |
| `src/components/ui`, `src/components/shared`             | UI primitives and composed feedback, branding, and form components                         |
| `src/lib/api`, `src/lib`, `src/hooks`                    | OpenAPI-generated types, HTTP and query behavior, formatting, form conventions, and timing |
| `src/i18n/ar`, `src/i18n/en`, `src/styles`, `src/assets` | Language resources, semantic styles, and ETA artwork                                       |
| `tests/unit`, `tests/e2e`                                | Vitest, React Testing Library, MSW, Playwright, and axe                                    |

Keep routes thin and group business code with its feature. Keep server state in TanStack Query and use local state for interaction. Reuse shared primitives when an actual feature needs them. Keep unrelated roles and chart code outside the entry bundle.

## Development and deployment

Use Node 22.22 or newer in the Node 22 series and the checked-in npm lockfile.

```sh
npm ci
npm run dev
npm run build
npm run preview
```

For local development, `VITE_API_URL` defaults to `/api/v1` and Vite proxies it to `http://localhost:8000`. Set `VITE_API_PROXY_TARGET` to override the development proxy destination. The root dev Compose file supplies the internal API address for the UI service and mounts source code for hot reload. Use the root project instructions to start the backend and frontend together. [Project README](../README.md)

For production, build the root production Compose `ui` service with `VITE_API_URL=/api/v1` or a trusted HTTPS URL ending in `/api/v1`. With a same-origin path, the deployment ingress sends `/api/v1` to FastAPI and app routes to Nginx. Nginx serves the SPA on direct navigation, caches hashed assets, and revalidates the app entry. The production build binds the public API origin into the CSP. Use exact trusted HTTPS origins in backend configuration for credentialed calls. Only public configuration belongs in Vite variables.

## Branding, appearance, and language

The original ETA JPEG is preserved as `src/assets/eta.jpg` and its optimized WebP serves login, the Super Admin workspace, and the favicon. The owner workspace uses `GET /my/merchant` for the localized merchant name and `GET /my/merchant/logo` for its logo. Employees read their assigned merchant and branch display names from `GET /my/merchant/branding` and its PNG from `GET /my/merchant/branding/logo`. Neither employee endpoint accepts a tenant identifier. Both check the live account, assigned branch, and subscription coverage. The shell caches display names within the account’s tenant scope and uses a neutral icon when a logo is unavailable.

The stylesheet defines semantic surface, foreground, border, focus, and status tokens. The default primary is `#1E3A5F`, secondary is `#475569`, accent is `#2563EB`, the light background is `#F8FAFC`, and the dark background and surface are `#0F172A` and `#1E293B`. Custom colors choose a contrasting foreground and keep focus, success, warning, error, and information colors independent. The local font files are Inter variable and IBM Plex Sans Arabic regular and bold. Their Open Font Licenses are distributed with the frontend. [Inter license](public/licenses/inter.txt) · [IBM Plex Sans Arabic license](public/licenses/ibm-plex-sans-arabic.txt)

Arabic and System mode are the defaults. The bootstrap script applies signed-out device preferences before the first paint. Verified workspace content first appears with its own saved language, theme, and primary color. Account settings save locally by identity ID and reset independently. System mode follows the current OS setting. Appearance choices affect the application UI only.

Put static user-facing text in the language resources and use logical CSS properties. Flip directional icons where their meaning changes. Pass the active direction to dialogs, menus, toasts, and future table and chart controls. Use explicit language fields for dynamic content. The formatting helper identifies saved legacy text only when both translations are absent. Render personal names, identifiers, and merchant-provided content as text. Format timestamps in Asia/Hebron and keep exact points and monetary strings through formatting. Use backend previews and recorded results for business calculations. [Bilingual API handoff](../README.md#arabic-and-english-business-content)

## API contracts and security

The checked-in OpenAPI 3.1 snapshot comes from `app.openapi()` in the backend. Regenerate the TypeScript types with the pinned generator. To update the snapshot after a backend change, use a local development API or export `app.openapi()` offline in the backend environment. Production documentation stays disabled.

```sh
curl --fail http://localhost:8000/openapi.json --output src/lib/api/openapi.json
npm run api:generate
npm run api:check
```

Keep generated types separate from handwritten modules. Axios sends cookies only to the configured API and accepts paths under the API base. The browser supplies the Origin used by backend CSRF validation. The normalizer retains status, known machine codes, field errors, Retry-After, and the request reference for internal handling. The UI renders localized guidance from that information. [Authorization matrix](../LoyaltySaaSAPI/docs/authorization.md)

### Administrative routes and guards

| Role           | Workspace   | Shared pages                                        |
| -------------- | ----------- | --------------------------------------------------- |
| Super Admin    | `/admin`    | `/admin/account`, `/admin/account/appearance`       |
| Merchant Owner | `/merchant` | `/merchant/account`, `/merchant/account/appearance` |
| Employee       | `/employee` | `/employee/account`, `/employee/account/appearance` |

`SessionGate` waits for identity or shows a recoverable error. `GuestOnly` directs authenticated users to their workspace. `RequireAccess` accepts explicit role, permission, merchant, and branch requirements. Its identity comes from FastAPI and grants come from `permissions`. Backend authorization applies to every operation. Owners retain the read access the backend authorizes when the subscription expires. The session gate shows employee coverage restrictions separately from expired or revoked credentials. The return-destination allowlist accepts the current role’s workspace, account, and nested appearance paths.

One lazy-loaded workspace shell stays mounted while staff navigate. Its header exposes language, theme, and account actions. Desktop navigation stores its collapsed state per account. Smaller screens use a modal drawer with browser-managed focus and Escape handling. The account menu opens the existing password form and session controls. Appearance settings apply changes live to the workspace and display the selected primary color and its contrast. The content error boundary keeps navigation available when a page fails to load. [Native modal dialog](https://developer.mozilla.org/en-US/docs/Web/API/HTMLDialogElement/showModal)

Use `src/features/workspace/navigation.ts` to add links when their routes are implemented. Each entry supports explicit role, grant, and tenant requirements, children, and an optional requirement for confirmed subscription coverage. Apply equivalent checks to the route and continue enforcing the API’s own authorization. The workspace, account, and appearance links are available to all verified roles. `/admin/merchants` is available to Super Admins and groups merchant, branch, and owner management by merchant.

Merchant setup keeps the three wizard steps in memory and sends one atomic creation request. Completed steps are available for review and editing. The English name suggests a slug until an administrator edits it manually. Generating it again resumes suggestions from the English name. Logo upload follows confirmed creation and can be retried for that merchant. If the creation result is uncertain, check the list for the submitted slug before sending another creation request.

Account settings verify a changed email before asking for the current password. The final save applies all profile changes together. The response updates the current identity, and appearance preferences stay scoped to the immutable account ID.

Branch forms can read device location after an explicit request in a secure browser context. Manual coordinates remain available. The weekly editor applies hours or closure to selected days and keeps other days intact. Times are interpreted in `Asia/Hebron` and can span midnight.

When translation assistance is enabled by the API, opt in on a merchant or branch form to suggest translations for public business text. Suggestions run on blur when the other language is empty. Replacing existing text requires confirmation. Manual entry and submission remain available if a suggestion fails.

| Workspace      | Planned module order                                                                                                                                                                          |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Super Admin    | Dashboard, Merchants, Branches, Merchant Owners, Subscriptions, Payments, Pricing Settings, Wallet Administration, Marketing Administration, Analytics and Reports, Account Settings          |
| Merchant Owner | Dashboard, Customers, Loyalty Transactions, Rewards, Branches, Employees, Digital Loyalty Cards, Marketing Campaigns, Analytics and Reports, Subscription, Loyalty Settings, Account Settings |
| Employee       | Dashboard, Customers, Earn Points, Redeem Rewards, Loyalty Transactions, Leaderboard, Account Settings                                                                                        |

### Session lifecycle

`createSession` manages identity in memory and shares it with React through `AuthProvider`. Login and refresh establish backend identity and `/auth/me` verifies an existing session. Current-device sign-out revokes the current session. Password change and sign-out on all devices revoke all sessions, including the current one. Password text goes to the API as entered. The backend controls token lifetimes, cookie scope, session status, and rotation. Local storage holds appearance preferences and opaque cross-tab coordination markers. HTTP credentials stay in HttpOnly cookies.

Authenticated feature requests use `session.request`. Only an eligible `401 AUTHENTICATION_REQUIRED` on a GET can trigger one replay, after a successful session check or refresh. Authorization failures prompt a fresh identity check where appropriate. Sensitive writes are never automatically replayed. Account transitions abort obsolete reads and discard the prior query cache. Network and temporary service errors allow recovery without treating an outage as a confirmed logout.

Web Locks serialize cookie changes across tabs on the same origin and storage partition. Waiting tabs check `/auth/me` before rotating. The client commits an opaque IndexedDB marker before sending refresh, so another tab can detect an interrupted or ambiguous rotation even when localStorage is blocked. BroadcastChannel and storage events notify other tabs of a session change. If `/auth/me` can verify a renewed session, it can recover without another refresh. Persistent uncertainty requires sign-out and sign-in. Browsers that lack Web Locks or cannot commit the IndexedDB marker require sign-in when access expires. The app keeps credentials in HttpOnly cookies. [Web Locks](https://developer.mozilla.org/en-US/docs/Web/API/Web_Locks_API) · [IndexedDB transaction durability](https://developer.mozilla.org/en-US/docs/Web/API/IDBTransaction/durability)

Use query keys whose scope includes the account, merchant, and branch. A scope change replaces the QueryClient and cancels the old client's pending work. Use the provided AbortSignal for reads. Keep cache in memory, invalidate only affected keys after mutations, and preserve previous results while fetching a new page. Queries retry transient connection or service errors once. Mutations and rate-limited requests have no automatic retry.

Use TanStack Table in manual pagination, filtering, and sorting modes and pass backend totals to the view. Start at 20 rows and allow 10, 20, 50, and 100 within endpoint limits. Debounce text input by 350 ms, apply select filters immediately, and submit date filters when the range is valid. Reset the page when criteria change. Use URL parameters for shareable, non-sensitive criteria and pass the complete filter state in the query key. Keep phone numbers, tokens, and other sensitive input out of URLs.

## Forms and feedback

Validate on blur, revalidate during correction, and validate all fields on submit. Use the field label and native required semantics together. Map backend field issues against the form's known paths and focus the first invalid input. Keep entered values on recoverable failures. Use the submission lock with the pending button to block duplicate writes. For future forms that accumulate unsaved work, use React Router navigation blocking and the browser leave prompt while the form is dirty. Use the confirmation dialog for sensitive actions.

Delay loading indicators for 300 ms and keep a visible indicator for at least 300 ms. New results and form state settle immediately. The extended-wait message appears at five seconds. Keep existing content visible during background refresh. Loading, success, empty, filtered-empty, and error states use the same feedback components. Show safe retry options and honor `Retry-After` before enabling a retry.

## Wallet presentation

Public enrollment and the loyalty information page use merchant-scoped branding. The private card shows the current points or stamp balance and its copyable customer code. Stamp designs support up to 12 visible positions while balances can accumulate independently. Publisher, device and notification acceptance steps are in the [Wallet deployment guide](../deploy/wallet-production.md).

## Verification

After signing in as Super Admin, open **Subscriptions** to filter branch coverage and expand expiration reminders. Open a branch to preview a trial, purchase, or renewal and review its period and payment histories. Use a merchant's **Subscription coverage** tab to select multiple branches and preview each purchase or renewal before confirming one payment. Each branch keeps its own dates and payment allocation. Open **Settings → Pricing** for USD pricing and **Payments** for individual or combined receipts. WhatsApp actions open a localized draft for manual sending.

**Wallet** shows provider readiness, observed card records, and update jobs. **Marketing** shows campaign delivery results and eligible proximity locations. Public enrollment and recovery links use the existing customer proof cookie to access wallet actions. The production host and official badge setup are documented in the repository's [Wallet deployment guide](../deploy/wallet-production.md).

Run the subscription browser tests against the production preview after a build. For the real workflow, use the disposable Compose fixture setup below and run the live file separately.

```powershell
npm.cmd run build
npm.cmd run test:e2e -- tests/e2e/billing.spec.ts
$env:PLAYWRIGHT_AUTH_REAL='1'
$env:PLAYWRIGHT_BASE_URL='http://localhost:5173'
npm.cmd run test:e2e -- tests/e2e/billing-real.spec.ts --project=chromium
Remove-Item Env:PLAYWRIGHT_AUTH_REAL,Env:PLAYWRIGHT_BASE_URL
```

```sh
npx playwright install chromium firefox webkit
npm run verify
npm ls --all --depth=0
npm audit
```

`npm run verify` runs lint and formatting checks, strict type checking, API type consistency, Vitest coverage, a production build, and Playwright on Chromium, Firefox, and WebKit. The browser suite covers Arabic and English at mobile, tablet, and desktop sizes, light and dark modes, keyboard and dialog focus, and axe WCAG AA checks. Set `PLAYWRIGHT_BASE_URL` to run the same browser tests against an isolated Docker deployment. MSW only runs in the test process.

Run the live suite against a fresh, isolated development Compose project with `DATABASE_NAME=auth_fixture`, `ACCESS_TOKEN_EXPIRE_MINUTES=1`, and the existing trusted origin `http://localhost:5173`. After migrations, pipe `tests/fixtures/auth_seed.py` into `docker compose exec -T api python -` using that project’s Compose arguments. The script checks the application environment and actual database name before creating fixtures. The live suite changes one fixture password. Use a fresh disposable database and Redis for repeated runs.

```powershell
$env:PLAYWRIGHT_AUTH_REAL='1'
$env:PLAYWRIGHT_BASE_URL='http://localhost:5173'
npm run test:e2e -- --project=chromium
Remove-Item Env:PLAYWRIGHT_AUTH_REAL,Env:PLAYWRIGHT_BASE_URL
```

For local production-mode verification, use an isolated production Compose project with `APP_ENV=production`, `COOKIE_SECURE=true`, `DATABASE_NAME=auth_fixture`, and `VITE_API_URL=/api/v1`. Use the normal production migration and runtime roles. Place a loopback-only HTTPS ingress at `https://127.0.0.1.nip.io:16443`. Route `/api/v1` to FastAPI and other paths to the production Nginx UI. Configure that exact origin in `PUBLIC_BASE_URL` and `CORS_ORIGINS`, run the seed against the disposable database, then set `PLAYWRIGHT_BASE_URL` to the fixture URL. Playwright accepts the self-signed certificate only for this fixture origin. Run the full live suite against fresh fixtures per engine, or select the refresh tests for additional engines so the fixture’s shared IP rate limit and password change retain their normal behavior. This setup verifies local production-mode integration. Public deployment still uses its own trusted HTTPS ingress.

The live suite checks browser cookies, CSRF, renewal after natural expiry, concurrent tabs, storage restrictions, authorization, branding, and session revocation. A one-minute access lifetime is used only in these disposable fixtures.

## Audit inventory

Use [router.tsx](src/app/router.tsx) as the route inventory source. Tab, branch, search and pagination variants share their parent route.

| Surface                   | Routes and dialogs to exercise                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Public and authentication | `/`, `/login`, `/enroll/:code`, `/recover`, `/wallet`, `/rewards/:slug` and the not-found route. Include the proof-cookie flow, Wallet provider selection, consent withdrawal and private rewards.                                                                                                                                                                                    |
| Super Admin               | `/admin`, `/admin/merchants` and its wizard, merchant details, edit, branches, branch editor, owner and subscription descendants. Include individual and bulk checkout, period history, payment and receipt views, settings, Wallet and marketing monitoring, and account and pricing redirects.                                                                                      |
| Merchant Owner            | `/merchant`, rewards and its editors, marketing and its editor and campaign detail routes, card design, branches and branch settings, employees and their editors, subscription, service, customer list and detail, transactions, loyalty, analytics and settings. Include registration, code/QR lookup, earning, redemption, phone edit, recovery and campaign confirmation dialogs. |
| Employee                  | `/employee`, settings, service, customers and customer details, transactions and rewards as authorized. The shared operation dialogs and account redirects use the same components as the owner workspace.                                                                                                                                                                            |

The narrow-layout sweep opened 31 routes over local HTTPS at 320 × 430 in Arabic RTL and dark mode. Short registration dialog screenshots at 320 × 360 and 768 × 360 showed the scrolled, keyboard-focused action row. Quick Customer Service uses one branch-selection prompt when the owner has no selected branch. Dynamic detail and state coverage comes from the browser scenarios for those workflows.

The checks below map the frontend standards to verification entry points. The suites exercise representative scenarios. Dynamic URLs, native keyboards and physical cameras require their own acceptance checks.

| Standard                             | Local evidence                                                                                                                                                        |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Stack and dependencies            | `npm ci`, `npm ls`, `npm audit` and the production build.                                                                                                             |
| 2. Architecture and types            | TypeScript, ESLint and the shared workspace route and operation tests.                                                                                                |
| 3. Server state                      | Merchant list and workspace tests exercise URL criteria, page correction, debounced search, filtered empty states and status invalidation.                            |
| 4. UI states                         | Dashboard, workspace, auth and feedback suites cover errors, recovery, empty and populated content.                                                                   |
| 5. Loading behavior                  | Feedback and core form suites cover the shared timing and submission primitives.                                                                                      |
| 6. Forms                             | Wizard, phone, workspace and subscription tests exercise Zod, existing React Hook Form validation and server errors.                                                  |
| 7. Shared UI                         | Customer details, confirmations, dialogs, table and filter components are shared. The short-height registration test checks real keyboard focus restoration on close. |
| 8. Design system                     | Appearance tests exercise the central tokens, both themes and reduced-motion settings.                                                                                |
| 9. Localization                      | Browser suites exercise Arabic and English in both directions, including localized dynamic fields.                                                                    |
| 10. Route, rendering and cache state | Workspace suites cover query keys, lazy routes and returned filters. Production bundle output measures eager and lazy assets.                                         |
| 11. Accessibility                    | Axe, keyboard tests, visible focus, route blockers and confirmation tests. Short-height operation dialog screenshots supplement the responsive width matrix.          |
| 12. Auth and data isolation          | Real HTTPS checks verify secure cookies, route gates, coordinated refresh and live API rejection. Unit tests cover query cache cleanup.                               |
| 13. Business values                  | Ledger, receipt, voucher, history and date tests cover exact amounts and local dates.                                                                                 |
| 14. Test stack                       | Vitest and Playwright exercise the supported browser engines.                                                                                                         |
| 15. Performance and maintenance      | Lint, generated-contract checks, bundle measurements, API workload tests and bounded campaign and worker batches.                                                     |
