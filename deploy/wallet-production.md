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

### Diagnose a queued worker and the Vanilla issuance failure

Run these read-only checks on the VPS. The commands locate the running production containers using their Compose labels, without loading the Compose files or interpolating environment variables. The output contains deployment metadata, effective enablement flags, aggregate job state and allowlisted log fields.

```bash
app_dir=/opt/eta-loyalty/app
git -C "$app_dir" rev-parse --short HEAD
container_for() {
  docker ps -q --filter "label=com.docker.compose.project.working_dir=$app_dir" \
    --filter "label=com.docker.compose.service=$1"
}
api=$(container_for api)
worker=$(container_for wallet-worker)
ui=$(container_for ui)
for id in "$api" "$worker" "$ui"; do
  [ -z "$id" ] || docker inspect --format '{{.Name}} {{.Image}} {{.State.Status}} restarts={{.RestartCount}}' "$id"
done
for id in "$api" "$worker"; do
  [ -z "$id" ] || docker logs --since '2026-12-29T12:05:00+02:00' \
    --until '2026-12-29T12:25:00+02:00' "$id" 2>&1
done | python3 -c '
import json, sys
events = {"wallet_worker_started", "wallet_worker_stopped", "wallet_worker_database_error", "wallet_worker_cleanup_error", "wallet_worker_job_error", "wallet_update_failed", "marketing_poll_failed", "subscription_expiration_poll_failed"}
keep = ("timestamp", "event", "reason", "stage", "provider_status", "differing_fields", "error", "sqlstate", "provider", "apple", "google", "attempts")
for line in sys.stdin:
    try:
        item = json.loads(line)
    except ValueError:
        continue
    if item.get("request_id") == "3724fa0ee4f34344b21b46c877deb482" or item.get("event") in events:
        print(json.dumps({key: item[key] for key in keep if key in item}))
'
for id in "$api" "$worker"; do
  if [ -z "$id" ]; then continue; fi
  printf '\n%s\n' "$id"
  docker exec -i "$id" python - <<'PY'
import asyncio
from sqlalchemy import text
from app.core.config import settings
from app.core.redis import create_redis
from app.db.database import SessionLocal
from app.features.wallet.health import heartbeat_key


async def main():
    for key in ("APPLE_WALLET_ENABLED", "APPLE_APNS_ENABLED", "GOOGLE_WALLET_ENABLED",
                "APPLE_PROMOTIONAL_DELIVERY_ENABLED", "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED"):
        print(key, getattr(settings, key, "missing"))
    async with create_redis() as redis:
        print("Redis ping", await redis.ping(), "worker heartbeat TTL", await redis.ttl(heartbeat_key()))
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for query in (
            "SELECT version_num FROM alembic_version",
            "SELECT has_table_privilege('wallet_update_jobs', 'SELECT'), has_table_privilege('wallet_update_jobs', 'UPDATE'), has_table_privilege('wallet_update_jobs', 'DELETE')",
            """SELECT CASE WHEN pass_id IS NOT NULL THEN 'APPLE' WHEN google_class_id IS NOT NULL
                   THEN 'GOOGLE_CLASS' ELSE 'GOOGLE_OBJECT' END, status, attempts, last_error,
                   COUNT(*), COUNT(*) FILTER (WHERE next_attempt_at <= statement_timestamp()),
                   MIN(next_attempt_at AT TIME ZONE 'UTC')
                   FROM wallet_update_jobs GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3 LIMIT 30""",
            "SELECT review_status, COUNT(*) FROM google_wallet_classes GROUP BY 1",
        ):
            try:
                async with db.begin_nested():
                    print((await db.execute(text(query))).all())
            except Exception as exc:
                print(type(exc).__name__)


asyncio.run(main())
PY
done
```

If a container is missing from the output, use `docker ps --format '{{.ID}} {{.Names}}'` to identify the production containers, then set the variables to their IDs. Compare the API and worker image IDs, provider flags and grants. Job rows report total and due counts separately. A due job with zero attempts alongside a live Redis heartbeat can indicate that the provider claim loop did not start or that its claim transaction failed. The request-ID log distinguishes the issuance stage, provider status and any reconciliation field names. Repeat the log query with a fresh request ID and timestamp if the original logs have rotated.

In the isolated production deployment, the worker reported healthy while campaign and expiration polls emitted `InvalidRequestError`. A fresh worker process reproduced missing authentication and authorization ORM relationships. The worker now registers those models and validates the mappings before publishing its heartbeat. After an authorized rollout, check that due jobs advance from zero attempts, campaign polls succeed, and an already installed card retrieves its updated data. Compare the production log before treating the local reproduction as confirmation of the live incident.

If the Vanilla log reports reconciliation failure, compare only field names on the existing class and object records. Run this with the API container ID from the checks above. It issues only Google GET requests and discards all customer and provider field values.

```bash
docker exec -i "$api" python - <<'PY'
import asyncio
from sqlalchemy import select, text
from app.db.database import SessionLocal
from app.features.merchants.model import Merchant
from app.features.wallet import google_service
from app.features.wallet.google import GoogleError, GoogleWallet, _differences, load_google_credentials, review_status
from app.features.wallet.model import GoogleClass, GoogleObject


async def main():
    client = GoogleWallet(load_google_credentials())
    try:
        for collection, model in (("loyaltyClass", GoogleClass), ("loyaltyObject", GoogleObject)):
            async with SessionLocal.begin() as db:
                await db.execute(text("SET TRANSACTION READ ONLY"))
                ids = list(await db.scalars(select(model.id).join(Merchant, Merchant.id == model.merchant_id)
                    .where(Merchant.slug == "vanilla").order_by(model.updated_at.desc()).limit(5)))
                desired_records = [(await google_service._snapshot(db, model, target))[1] for target in ids]
            print(collection, "sampled", len(desired_records))
            for desired in desired_records:
                try:
                    current = await client.request("GET", f"{collection}/{desired['id']}")
                    client._validate_identity(collection, current, desired)
                    print("review", review_status(current) if model is GoogleClass else "not applicable",
                          "differing fields", sorted(_differences(collection, current, desired)))
                except GoogleError as exc:
                    print(collection, "reason", exc.code, "provider status", exc.status)
    finally:
        await client.aclose()


asyncio.run(main())
PY
```

For the reported December 26 Android attempt, the provider's read-only class listing returned one ETA-format class in Draft. The issuer lookup and public PNG succeeded. A Draft class cannot issue an object. After deployment, the next authorized issuance request submits that existing class for review under its original ID. Review and Android device acceptance are separate steps. [Google class review](https://developers.google.com/wallet/reference/rest/v1/loyaltyclass)

The December 28 issuance failure reached Google successfully and was blocked by the API's class reconciliation check. A read-only comparison found two approved classes where Google returned the bilingual names only in their localized fields and changed the case of the six-digit background color. The API compares the effective default names and the color value, and still verifies the full desired translations and existing resource IDs. When a PATCH response remains different, a single GET checks what Google stored. A persistent mismatch fails closed with `GOOGLE_RECONCILIATION_REQUIRED` and logs only the differing field names. After an authorized rollout, retry issuance through the existing customer flow. An approved class with matching branding should need no PATCH. Verify issuance and physical installation separately. [Google loyalty class fields](https://developers.google.com/wallet/reference/rest/v1/loyaltyclass)

A subsequent December 28 issuance failure on deployed `9543e5d` reached object synchronization. Read-only VPS data showed `qrCode` on both sampled objects and verified the class and barcode values matched. The reconciler now accepts Google's documented aliases `qrCode` and `qrcode` for `QR_CODE`. Class ID, object ID, and barcode value remain exact. After rollout, check for a successful issuance response through the existing customer flow, then save and update the same pass on Android. Record only the HTTP status, sanitized reason, and physical observation. [Google barcode types](https://developers.google.com/wallet/reference/rest/v1/BarcodeType)

The December 28 object readback used `Points` with a string balance. One provider class referenced an older versioned merchant logo that returned `404` while the current public program logo returned a PNG. The existing class synchronization derives the current versioned URL from merchant branding. After an authorized rollout, verify that the class stores a reachable URL after synchronization and check its review state before issuing. Preserve the class and card IDs.

The December 29 Vanilla request logged `GOOGLE_RECONCILIATION_REQUIRED` during `object_sync` with only `loyaltyPoints` differing. Individual Google GETs for both Vanilla objects returned the expected English and Arabic `localizedLabel` and an integer string balance. Google omitted the duplicate plain `label`. Object reconciliation now uses the localized default for that absent label when the outgoing payload contains a localized label. It still verifies the entire outgoing localized label and the exact balance string, and rejects balances containing a second populated representation. The old matcher reproduced the production `503` with this response shape on new stamp cards and when updating an existing card after a program switch. After an authorized rollout, retry the existing customer card, verify HTTP `200`, and check that earning and redemption update the same installed Android card. [Google loyalty points fields](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject#LoyaltyPoints) · [Localized label defaults](https://developers.google.com/wallet/reference/rest/v1/LocalizedString)

When switching back to Points, the API explicitly clears the old localized stamp label. Google's partial updates preserve omitted nested fields. The return-to-Points regression verifies removal of the stamp label while keeping the same object, class and zero balance. [Google Wallet partial updates](https://developers.google.com/wallet/retail/loyalty-cards/resources/performance-tips#patch)

## Accept Wallet campaigns and proximity on devices

Apply migration `0023_wallet_promotion_channels` and runtime grants through the established deployment procedure. Keep `APPLE_PROMOTIONAL_DELIVERY_ENABLED` and `GOOGLE_PROMOTIONAL_DELIVERY_ENABLED` disabled until you have authorized a controlled test. Apple campaign delivery also needs the existing signing certificate, registered device, and APNs worker. Google needs an approved class, publishing access or a permitted test account, and a provider-reported saved card. [Apple loyalty offers](https://developer.apple.com/wallet/loyalty-passes/) · [Google Publishing Access](https://developers.google.com/wallet/retail/loyalty-cards/getting-started/request-publishing-access)

Apply `0024_wallet_notification_title` before starting a release that reads branch notification titles. The title defaults to the merchant name. A configured title supplies the English organization name and the bilingual balance-change copy in Apple passes. The operating system chooses the rendered notification header. Campaigns retain their own localized subject and content. [Apple pass fields](https://developer.apple.com/documentation/walletpasses/pass)

For an explicitly authorized campaign test, enable the intended provider's promotional flag through the existing production environment for both API and worker. Compare both effective settings with the read-only checks above. Confirm that merchant marketing is enabled and the preview counts at least one consenting, covered recipient with the required installed or saved card. Send to the selected test customer, inspect provider-specific history, and record visible presentation on the device separately. Recheck consent withdrawal and restore the gates to their agreed production values after the controlled test.

Use separate points and stamp customers, or a merchant with zero balances across all branches to verify a unit switch. On the same saved card, verify owner and employee earning, redemption, branding changes, and a switch after the balance returns to zero. In stamps mode check the signed Apple strip and the Google object hero. Browser previews can show the chosen preset icons. Wallet artwork uses checkmarks or the uploaded image within the provider image slot and keeps the actual balance in the native balance field. Test an original merchant class and, where approved, a branch class for a new card. [Apple pass updates](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes) · [Google loyalty object fields](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject)

For each provider, verify a manual birthday campaign, a scheduled annual birthday and a reward eligibility transition before and after repeating the same operation. Approach a configured branch, leave the area, and approach again with Wallet and location permissions granted. Apple can display localized relevance text within the smaller of its system range and the pass maximum. Google uses `merchantLocations` and its own nearby notification rules. Check lock-screen, sound, and screen wake observations separately. Verify iPhone Safari's optional registration birthday, camera scanning, card code, balance, and public program link on the physical device. [Apple pass relevance](https://developer.apple.com/documentation/walletpasses/showing-a-pass-on-the-lock-screen) · [Google Wallet notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications)

Automatic Apple reward alerts use a local limit of three queued reward updates per customer in 24 hours. Manual and birthday campaigns keep the merchant's existing daily allowance. Google applies its own per-card limits.

1. Use designated test customers and covered branches. On Android, verify that issuance returns HTTP `200`, save the pass, earn and redeem, and confirm the balance changes on the same card. In the Wallet Console, verify class review, publishing status, and a public HTTPS logo that loads without authentication.
2. On iPhone, install the signed pass and confirm registration. Send a manual Apple birthday or loyalty campaign to the consenting test customer. Check the campaign's APNs acceptance history and separately check visible pass content and optional alerts. Without reinstalling, verify that an automatic birthday test and an earn-to-reward transition update the existing pass. Follow the same workflow for a consenting Google test card and a campaign using both providers. Withdraw consent and verify that later promotional delivery is skipped while balances still synchronize.
3. In Loyalty Card → Proximity, set a known covered branch location. Test Apple and Google separately while moving inside and outside the area with location and Wallet permissions enabled. Confirm the expected branch list and Apple relevance text. Repeat with each provider disabled and verify that the updated pass no longer uses that branch for its relevance. Record warnings, visible notifications, sound, and screen wake only when observed on the device.
4. Test employee earning and redemption in the assigned branch, authorized recovery and single-use link consumption, and an unauthorized employee's inability to generate a link. On a phone, enter an optional leap-day birthday in both layouts without overflow. Scan the registration and customer QR codes with the physical camera and verify that closing the scanner stops the camera session.

When the browser reports a Wallet failure, record the issuance HTTP status and code from the Network panel. Use the local attempt time to select a narrow window in the read-only VPS log check below. It prints allowlisted diagnostics without response bodies or signed URLs. Use the deployment script's Compose project if it explicitly names one.

```bash
cd /opt/eta-loyalty/app
docker compose --env-file .env -f docker-compose.prod.yml logs --no-color --no-log-prefix \
  --since '2026-12-28T15:21:00+02:00' --until '2026-12-28T15:27:00+02:00' api |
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
        if isinstance(reason, str) and re.fullmatch(r"GOOGLE_[A-Z_]{1,55}", reason):
            provider_status = row.get("provider_status")
            stage = row.get("stage")
            if stage not in ("configuration", "class_sync", "class_review", "object_sync", "save_jwt"):
                stage = "unknown"
            print(stamp, stage, reason, provider_status if type(provider_status) is int else "unknown")
    if row.get("event") == "request_completed" and row.get("route") == "/public/customers/google-wallet/{slug}":
        status = row.get("status")
        if type(status) is int:
            print(stamp, "issuance HTTP", status)
'
```

An issuance `409` with `GOOGLE_CLASS_REVIEW_REQUIRED` means the API is waiting for the class to become usable. `GOOGLE_CLASS_REJECTED` means review rejected the class, which requires checking the class in the Wallet Console. A `503` with `GOOGLE_WALLET_UNAVAILABLE` means the application API did not return a save link. The issue log distinguishes provider access, rejections, coordination, and signing. No Google save page is involved when this API response is returned. An issuance `200` confirms that the API returned a signed URL. If Google rejects that URL, record the exact Google screen message and time, confirm the same class is approved in the Wallet Console, and repeat with the designated test device and Google account. Share only the sanitized output and the screen message. Keep signed URLs, customer data, and credentials private.

The following checks use the running service configuration. They print feature flags, credential readability, readiness, and aggregate database state. An issuer GET can confirm read access with the configured credential. Publishing eligibility is available separately in the Wallet Console. Cardholder fields, class and object identifiers, private files, and provider payloads are omitted.

```bash
cd /opt/eta-loyalty/app
git rev-parse --short HEAD
docker compose --env-file .env -f docker-compose.prod.yml --profile wallet ps api ui wallet-worker
docker compose --env-file .env -f docker-compose.prod.yml exec -T api python - <<'PY'
import asyncio
from pathlib import Path
from urllib.request import urlopen

from sqlalchemy import text

from app.core.config import settings
from app.db.database import SessionLocal
from app.features.wallet.google import GoogleError, GoogleWallet, load_google_credentials


async def main():
    print("Production mode", settings.APP_ENV == "production")
    print("Google Wallet enabled", settings.GOOGLE_WALLET_ENABLED)
    print("Issuer and service project configured", bool(settings.GOOGLE_WALLET_ISSUER_ID and settings.GOOGLE_WALLET_PROJECT_ID))
    path = Path(settings.GOOGLE_WALLET_CREDENTIALS_PATH or "")
    print("Credential mount available", path.is_file())
    with urlopen("http://127.0.0.1:8000/health/ready", timeout=5) as response:
        print("Internal readiness HTTP", response.status)
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for label, query in (
            ("Local class review counts", "SELECT COALESCE(review_status, 'UNKNOWN'), count(*) FROM google_wallet_classes GROUP BY 1"),
            ("Local object counts", "SELECT count(*), count(issued_at) FROM google_wallet_objects"),
            ("Google job counts", "SELECT status, count(*) FROM wallet_update_jobs WHERE google_class_id IS NOT NULL OR google_object_id IS NOT NULL GROUP BY status"),
        ):
            print(label, (await db.execute(text(query))).all())
    if settings.GOOGLE_WALLET_ENABLED:
        try:
            credential = load_google_credentials()
        except RuntimeError:
            print("Google credential configuration rejected")
            return
        client = GoogleWallet(credential)
        try:
            await client.request("GET", f"issuer/{settings.GOOGLE_WALLET_ISSUER_ID}")
            print("Google issuer GET HTTP 200")
        except GoogleError as exc:
            print("Google issuer GET failed", exc.code, exc.status)
        finally:
            await client.aclose()


asyncio.run(main())
PY
```

## Customer enrollment migration

Revision `0016_customer_enrollment` adds nullable historical birth dates and a tenant-bound promotional consent record. Take a protected database backup under the existing deployment procedure. Apply migrations before rolling out the API and frontend together, then apply `deploy/runtime-grants.sql`. Runtime grants permit recording the initial choice and updating the withdrawal timestamp. A downgrade refuses to discard existing birth dates or consent records. Confirm the same-origin enrollment page and proof cookie over HTTPS before beginning controlled device tests.

## Existing subscription records

Revision `0014_branch_subscriptions` copies the exact dates from each period into its existing branch allocations. It preserves historical receipts and payments. Revision `0015_subscription_batches` links new independent payment rows to an immutable batch identifier. Financial totals aggregate those existing payment rows once. Historical shared payments appear at merchant level and belong to a branch only when the allocation can be determined from recorded data.

Inventory multi-branch periods and review suspicious dates against the contemporaneous quotes, receipts and payment ledger. Reconcile ambiguous records through separately authorized, audited corrections. The migration preserves their recorded dates and amounts. A downgrade can refuse coverage that exceeds the legacy merchant-wide overlap constraint.
