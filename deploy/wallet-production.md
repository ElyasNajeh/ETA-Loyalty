# ETA Loyalty Wallet deployment

Production uses `https://etaloyalty.com` for `PUBLIC_BASE_URL`, `CORS_ORIGINS` and `GOOGLE_WALLET_ASSET_BASE_URL`. The asset generator adds `/api/v1/public/merchants/{slug}/wallet-assets/{kind}/{version}` to that origin. Keep `VITE_API_URL=/api/v1`. Confirm that `www.etaloyalty.com` redirects to the canonical host over HTTPS.

## Provider configuration

| Setting | Production value or source |
|---|---|
| `APPLE_TEAM_ID` | `J4DZ27NYWB` |
| `APPLE_PASS_TYPE_ID` | `pass.com.eta.loyalty` |
| `APPLE_ORGANIZATION_NAME` | `ETA Technology` |
| `APPLE_WEB_SERVICE_URL` | `https://etaloyalty.com/apple-wallet` |
| `APPLE_APNS_HOST` | `https://api.push.apple.com` |
| `APPLE_CREDENTIALS_DIR` | `/opt/eta-loyalty/secrets/apple` |
| `APPLE_CERT_PATH`, `APPLE_KEY_PATH` | `/run/credentials/apple/pass.pem`, `/run/credentials/apple/pass-private.key` |
| `APPLE_WWDR_CERT_PATH`, `APPLE_ROOT_CERT_PATH` | `/run/credentials/apple/wwdr.pem`, `/run/credentials/apple/apple-root.pem` |
| `APPLE_TOKEN_ENCRYPTION_KEY` | Existing Wallet encryption secret, retained across deployments |
| `GOOGLE_WALLET_ISSUER_ID`, `GOOGLE_WALLET_PROJECT_ID` | `3388000000023258091`, `eta-loyalty` |
| `GOOGLE_WALLET_CREDENTIALS_HOST_PATH` | `/opt/eta-loyalty/secrets/google/service-account.json` |
| `GOOGLE_WALLET_CREDENTIALS_PATH` | `/run/credentials/google/service-account.json` |

Enable `APPLE_WALLET_ENABLED`, `APPLE_APNS_ENABLED` and `GOOGLE_WALLET_ENABLED` through the existing production environment once each provider is ready. The API verifies local credentials at startup for enabled providers. Give container UID or GID `10001` read access to the designated files and accessible parent directories, with restrictive permissions. Both overlays mount credentials read-only. Keep `.env` and `.env.migration` on the host using the existing deployment script's conventions.

The issuer confirmed that Google granted API and Publishing Access. A read-only issuer lookup verified service-account OAuth and access to the configured issuer. Each merchant class still follows Google's separate class review process. Provider-reported `hasUsers`, save link creation and device installation represent different evidence. [Google publishing access](https://developers.google.com/wallet/retail/loyalty-cards/getting-started/request-publishing-access)

## Host deployment contract

The existing restricted VPS script `/opt/eta-loyalty/scripts/deploy.sh` sources the helper from the verified checkout and retains its Compose project, exact-commit checks, migration environment and runtime grants.

After the script checks out and verifies its requested commit, reuse the script's existing Compose command and production flags as the `ETA_COMPOSE` Bash array. Source `/opt/eta-loyalty/app/deploy/wallet-compose.sh` from that checkout. Run these steps in order using the existing script's error handling.

1. Run `eta_wallet_configure /opt/eta-loyalty/app` before building the images. It appends provider overlays based on the effective Compose API environment. Use the resulting `ETA_COMPOSE` for the existing image build and startup commands.
2. Run `eta_quiesce` after the image build and exact remote SHA recheck. It stops the Wallet worker and API before migrations alter the schema.
3. Run the existing migration and reapply `deploy/runtime-grants.sql` with the existing migration credentials. The runtime can insert and read payment groups. Immutable payments and payment groups remain protected from update and delete.
4. Finish the existing API/UI readiness checks, then run `eta_wallet_start`. It waits for the Wallet worker on the private Compose network. Subscription expiration and scheduled campaign processing use the worker even when both providers are disabled. Keep the existing success marker after these checks.

Validate the host Nginx location for `/apple-wallet/v1/` against [Apple's pass web service documentation](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes). Preserve the URI, forward `Authorization` and `If-Modified-Since`, preserve response headers, disable caching, and exclude these requests from access logs. The API loopback listener serves the protocol. Keep the frontend same-origin routes `/wallet`, `/recover` and `/enroll/{code}` under the existing SPA fallback.

The official English and Arabic SVG badges are bundled locally. Their artwork and proportions are preserved. [Apple badge guidelines](https://developer.apple.com/wallet/add-to-apple-wallet-guidelines/)

## Controlled activation after CI/CD deployment

1. On the VPS, confirm the checked-out SHA is the one identified by the successful CI run. Verify API readiness, the worker's Compose health and the public capability response before changing flags.
2. In the existing production `.env`, enable `APPLE_WALLET_ENABLED=true` and `APPLE_APNS_ENABLED=true` for Apple, or `GOOGLE_WALLET_ENABLED=true` for Google. Activate one provider at a time. Retain all credential paths, keys and settings.
3. In the application directory, use the same base Compose array as the host deployment script. Reload the helper and reconcile the existing release images. The example uses the project name from `docker-compose.prod.yml`. Retain the host script's explicit project name if it supplies one.

```bash
cd /opt/eta-loyalty/app
git rev-parse HEAD
export LOYALTYSAAS_PROD_ENV_FILE=.env
ETA_COMPOSE=(docker compose --env-file .env -f docker-compose.prod.yml)
source deploy/wallet-compose.sh
eta_wallet_configure "$PWD" &&
  "${ETA_COMPOSE[@]}" --profile wallet up -d --no-build --wait api ui &&
  eta_wallet_start &&
  "${ETA_COMPOSE[@]}" --profile wallet ps &&
  curl --silent --show-error --fail https://etaloyalty.com/api/v1/public/wallet/capabilities
```

If activation fails, restore that provider's flag to `false`, also setting `APPLE_APNS_ENABLED=false` when disabling Apple. Run the same commands with a fresh base `ETA_COMPOSE` array. Subscription expiration and scheduling continue through the worker.

## Live acceptance

Use a disposable merchant, covered branch and consenting test customer. Confirm enrollment or assisted recovery and check the browser card before provider testing.

1. On iPhone, open the official Apple badge and install the signed pass. Confirm that Apple registers the device. Earn and redeem points, then check the job, APNs acceptance and actual pass refresh. Compare the serial after the update. Check assisted recovery and proximity at an eligible and an omitted location.
2. On Android, confirm issuer access and class review, check public HTTPS branding assets, and save the customer object through the official Google badge. Check that earning and redeeming points updates the same object. Verify recovery and supported proximity. Record each provider response separately from device behavior.
3. Inspect sanitized status and jobs in Super Admin Wallet Management. Keep `GOOGLE_PROMOTIONAL_DELIVERY_ENABLED=false` for device acceptance. Operational balance updates do not depend on promotional consent.

## Diagnose a Google Wallet save

For the reported December 26 Android attempt, the provider's read-only class listing returned one ETA-format class in Draft. The issuer lookup and public PNG succeeded. A Draft class cannot issue an object. After deployment, the next authorized issuance request submits that existing class for review under its original ID. Review and Android device acceptance are separate steps. [Google class review](https://developers.google.com/wallet/reference/rest/v1/loyaltyclass)

If the device still shows an issuer error, run this read-only VPS check for the reported local window. It prints issuance events and HTTP status from the API logs. Adjust the window for a later retry. Use the deployment script's Compose project if it explicitly names one.

```bash
cd /opt/eta-loyalty/app
docker compose --env-file .env -f docker-compose.prod.yml logs --no-color --no-log-prefix \
  --since '2026-12-26T00:00:00+02:00' --until '2026-12-26T12:40:00+02:00' api |
python3 -c '
import json, re, sys
for line in sys.stdin:
    try:
        row = json.loads(line)
    except ValueError:
        continue
    stamp = row.get("timestamp", "")
    if not isinstance(stamp, str) or not re.fullmatch(r"[0-9TZ:+.-]+", stamp):
        continue
    if row.get("event") == "google_wallet_issuance_unavailable":
        reason = row.get("reason", "")
        if isinstance(reason, str) and re.fullmatch(r"GOOGLE_[A-Z_]+", reason):
            provider_status = row.get("provider_status")
            print(stamp, reason, provider_status if type(provider_status) is int else "unknown")
    if row.get("event") == "request_completed" and row.get("route") == "/public/customers/google-wallet/{slug}":
        status = row.get("status")
        if type(status) is int:
            print(stamp, "issuance HTTP", status)
'
```

An issuance `409` with `GOOGLE_CLASS_REVIEW_REQUIRED` means the API withheld a save URL. An issuance `200` confirms that the API returned a signed URL. If Google rejects that URL, record the exact Google screen message and time, confirm the same class is approved in the Wallet Console, and repeat with the designated test device and Google account. Share only the sanitized output and the screen message. Keep signed URLs, customer data, and credentials private.

## Customer enrollment migration

Revision `0016_customer_enrollment` adds nullable historical birth dates and a tenant-bound promotional consent record. Take a protected database backup under the existing deployment procedure. Apply migrations before rolling out the API and frontend together, then apply `deploy/runtime-grants.sql`. Runtime grants permit recording the initial choice and updating the withdrawal timestamp. A downgrade refuses to discard existing birth dates or consent records. Confirm the same-origin enrollment page and proof cookie over HTTPS before beginning controlled device tests.

## Existing subscription records

Revision `0014_branch_subscriptions` copies the exact dates from each period into its existing branch allocations. It preserves historical receipts and payments. Revision `0015_subscription_batches` links new independent payment rows to an immutable batch identifier. Financial totals aggregate those existing payment rows once. Historical shared payments appear at merchant level and belong to a branch only when the allocation can be determined from recorded data.

Inventory multi-branch periods and review suspicious dates against the contemporaneous quotes, receipts and payment ledger. Reconcile ambiguous records through separately authorized, audited corrections. The migration preserves their recorded dates and amounts. A downgrade can refuse coverage that exceeds the legacy merchant-wide overlap constraint.
