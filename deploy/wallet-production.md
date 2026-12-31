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

### Task 06.01.5 · Multiple approach locations

The current Android reference is **POCO F6 Pro with HyperOS**. The Samsung results and older distances below are historical. The operator confirmed the four promotion and balance switches in both processes and a requested 1,000 m on both production branches. No new switch, worker, permission or mapping service is needed. On an authorized release apply Alembic through `0026_branch_approaches`, apply the normal runtime grants and run matching API, worker and UI versions. Check worker health and queue progress before testing.

* Primary coordinates stay on the branch. A private display label and one ordered JSONB array of at most nine additional pairs with optional labels belong to the same locked row. Points are read and replaced together, so no child joins or independent lifecycle are needed. The migration initializes an empty list. Downgrade refuses to discard saved labels or points. Existing single-point passes remain valid. A new or edited enabled setup needs a second legitimate point. Disabling both providers is possible without inventing one. Administrative edits of primary coordinates remain separate.
* Owners should record actual entrances or nearby approach routes. Use at most seven decimal places. Within a branch, both axes within one millionth of a degree count as duplicates, including the longitude wrap. Across eligible branches, a shared decimal coordinate rounded to six places consumes one slot. The first ranked occurrence supplies the message and radius. Labels are never sent to Wallet.
* Each provider takes active covered branches enabled for that provider. Primary locations come first, then the second point of each branch, then the third, and so on. Within each round the associated branch leads, followed by creation time and branch ID. Apple prioritizes the registration branch and takes ten. Its single maximum is the smallest included request. If all request 1,000 m the signed maximum is 1,000 m. Google takes ten on the shared class, preferring its branch when scoped, then up to ten different remaining points on the object, preferring its registration branch. The counts in the owner form describe saved eligible points before deduplication. A full set is never guaranteed on every card. The common coverage preview represents the default selection. Changing coordinates, coverage or eligibility updates existing resources through the same durable queues. Label-only edits need no provider update.
* Apple transaction previews lead with the real movement and balance before the configured title. The nearby fallback includes Arabic when no custom copy is supplied. Promotions and birthdays retain the actual changed offer with `%@`. No artificial pass mutations or application push options. Google chooses the nearby text, locale, timing and distance. Card translations and standalone consented promotions cannot set the nearby wording. Extra points give more legitimate places for relevance, without guaranteeing faster or repeated alerts.

**Device controls.** On iPhone check Wallet → pass → … → Pass Details → Automatic Updates, Allow Notifications and Suggest on Lock Screen where available. Check Settings → Notifications → Wallet for immediate delivery, Lock Screen, banners and previews, plus Location Services, Focus, Scheduled Summary, paired Watch routing, silent mode and haptics. Test face up, unobstructed. These settings allow presentation but cannot force it. On POCO check Settings → Notifications & status bar → App notifications → Google Wallet. Enable notifications, lock screen, floating alerts, sound and vibration where offered. Check the actual nearby notification category by long-pressing a delivered alert. Avoid Silent or DND. Check Wallet → profile → Wallet settings → Notifications and Google Play services notification permissions. Under app permissions allow precise location all the time for Wallet. Enable Google Location Accuracy, background data and, if restricted, App info → Battery saver → No restrictions. Compare [Background autostart](https://www.mi.com/my/support/faq/details/KA-507608/), [lock screen notifications](https://www.mi.com/global/support/article/KA-33182/) and [wake lock screen for notifications](https://www.mi.com/global/support/article/KA-03674/) if available. Names and channels vary by HyperOS version. Record the original settings first.

**Acceptance.** Repeat each row on both phones for existing and newly added cards, Wallet closed normally and phone locked. Record versions, language, network, Asia/Hebron action, queue, provider acceptance and first visible time, latency, sound, vibration, wake and whether opening Wallet was necessary. Use authorized test cards and consent. Never include private pass contents in the report.

| Scenario | iPhone baseline reported by operator | POCO baseline reported by operator | Repeat after release |
|---|---|---|---|
| Points earn and redeem, promotion, birthday | Seen, silent, no wake | Seen with sound and vibration | Both roles, actual balance, reward, title, no duplicate |
| Stamp earn and redeem | Pending | Pending | Verify integer balance, artwork, actual movement and alert |
| Existing one-point branch | Weak relevance | Vanilla nearby text seen, alert behavior unmeasured | Before changing settings record actual entry distance, dwell, wording and exit |
| Two or more genuine routes | Pending | Pending | Same card, route, speed and settings, approach from different directions, remain, leave fully, re-enter, count repeats, check removal and localization |

**Read-only VPS checks.** The first command checks the running switches in both processes. For current timing and coordinate comparisons run the following commands directly. The API signs a sample in memory and reads Google resources, with no APNs call or provider write. A rebuilt package cannot attest to what a handset last fetched. The API snapshot excludes unauthorized locations. Job update time is the last database transition, separate from provider acceptance or visible delivery.

```bash
for service in api wallet-worker; do
  container="loyaltysaas-prod-${service}-1"
  docker inspect --format '{{.Name}} {{.State.Status}} {{.State.StartedAt}}' "$container"
  docker exec -i "$container" python - <<'PY'
from app.core.config import settings
for name in ("APPLE_WALLET_ENABLED", "APPLE_APNS_ENABLED", "GOOGLE_WALLET_ENABLED",
             "APPLE_PROMOTIONAL_DELIVERY_ENABLED", "GOOGLE_PROMOTIONAL_DELIVERY_ENABLED",
             "APPLE_WALLET_BALANCE_NOTIFICATIONS", "GOOGLE_WALLET_BALANCE_NOTIFICATIONS"):
    print(name, getattr(settings, name, None) is True)
PY
done

docker exec -i loyaltysaas-prod-api-1 python - <<'PY'
import asyncio, io, json, zipfile, logging
logging.disable(logging.CRITICAL)
from sqlalchemy import select, text
from app.db.database import SessionLocal
from app.features.wallet import worker
from app.features.wallet.google import GoogleWallet, load_google_credentials
from app.features.wallet.model import GoogleClass, GoogleObject, WalletPass, WalletRegistration
from app.features.wallet.google_service import _snapshot
from app.features.wallet.passkit import load_credentials, sign_pass
from app.features.wallet.service import _content
from app.features.wallet.proximity import google_locations
from app.features.merchants.model import Merchant
async def check(slug):
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        tenant = await db.scalar(select(Merchant.id).where(Merchant.slug==slug))
        if tenant is None: return
        for query in (
            """SELECT latitude IS NOT NULL AND longitude IS NOT NULL AS paired, proximity_radius,
                apple_proximity_enabled, google_proximity_enabled FROM branches
                WHERE merchant_id=:mid ORDER BY created_at LIMIT 20""",
            """SELECT created_at, updated_at, status, attempts,
                CASE WHEN pass_id IS NOT NULL THEN 'Apple' WHEN google_class_id IS NOT NULL
                     THEN 'Google class' ELSE 'Google object' END AS resource
                FROM wallet_update_jobs WHERE merchant_id=:mid ORDER BY updated_at DESC LIMIT 20""",
            """SELECT c.started_at, r.apple_status, r.apple_accepted_at, r.google_status, r.accepted_at
                FROM marketing_campaign_recipients r JOIN marketing_campaigns c
                ON c.id=r.campaign_id AND c.merchant_id=r.merchant_id
                WHERE c.merchant_id=:mid ORDER BY c.started_at DESC LIMIT 20""",
        ):
            for row in await db.execute(text(query),{"mid":tenant}): print(slug,dict(row._mapping))
        checks=[]
        for model,kind in ((GoogleClass,"loyaltyClass"),(GoogleObject,"loyaltyObject")):
            targets=list(await db.scalars(select(model.id).where(model.merchant_id==tenant)
                         .order_by(model.created_at.desc()).limit(10)))
            for target in targets:
                _, desired, *_ = await _snapshot(db,model,target)
                checks.append((kind,desired["id"],desired.get("classId"),desired.get("merchantLocations",[])))
        pid = await db.scalar(select(WalletPass.id).join(WalletRegistration,
            WalletRegistration.pass_id==WalletPass.id).where(WalletPass.merchant_id==tenant)
            .order_by(WalletRegistration.created_at.desc()).limit(1))
        print(slug,"registered",bool(pid))
        if pid:
            content, _ = await _content(db,pid)
            with zipfile.ZipFile(io.BytesIO(sign_pass(content,load_credentials()))) as archive:
                card = json.loads(archive.read("pass.json"))
                print("signed",bool(archive.read("signature")),"max_m",card.get("maxDistance"),
                      "locations",len(card.get("locations",[])), "coordinates_match",
                      google_locations(card.get("locations"))==google_locations(content.relevance.get("locations") if content.active else None))
    client=GoogleWallet(load_google_credentials())
    try:
        for kind,ref,cid,expected in checks:
            remote=await client.request("GET",kind+"/"+ref)
            actual=remote.get("merchantLocations",[])
            print(slug,kind,"id_match",remote.get("id")==ref,"locations",len(actual),
                  "coordinates_match",google_locations(actual)==google_locations(expected))
            if cid:
                inherited=remote.get("classReference",{}).get("merchantLocations",[])
                print("saved",remote.get("hasUsers") is True,"class_match",remote.get("classId")==cid,
                      "inherited",len(inherited),"overlap",any(p in google_locations(inherited)
                      for p in google_locations(actual)))
            else: print("approved",remote.get("reviewStatus")=="APPROVED")
    finally: await client.aclose()
async def main():
    for slug in ("esspreso","vanilla"):
        try: await check(slug)
        except Exception as exc: print(slug,type(exc).__name__)
asyncio.run(main())
PY
```

### Task 06.01.4 notification evidence and acceptance

#### What the providers expose

* **Apple store cards on iPhone.** [Pass updates](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes) use a signed pass, registration, an empty JSON push over APNs, a changed serial list and authenticated download. The existing offer field and the numeric balance use [changeMessage](https://developer.apple.com/documentation/walletpasses/passfieldcontent). The localized balance format supplies the actual movement and passes the new field value through `%@`. A push alone cannot change that value. The [app APNs alert payload](https://developer.apple.com/documentation/usernotifications/generating-a-remote-notification) with sound and interruption level belongs to an app with permission. Pass issuers have no equivalent sound, haptic, wake, or critical-alert entitlement for this flow. The field format is unused on watchOS. [Apple DTS discussion](https://developer.apple.com/forums/thread/792314) illustrates the gap between a successful HTTP response and a device processing a pass. No relevant release note identified an issuer sound option for store cards. [Flight-specific live updates](https://developer.apple.com/documentation/walletpasses/creating-dynamic-airline-boarding-passes-by-using-semantic-tags) require a different pass use case.
* **Apple relevance.** [Pass properties](https://developer.apple.com/documentation/walletpasses/pass) and [lock-screen suggestions](https://developer.apple.com/documentation/walletpasses/showing-a-pass-on-the-lock-screen) allow up to ten locations and localized text. One pass-wide maximum uses the smallest configured included radius. Two 500 m settings request 500 m, while iOS can choose less. Relevance is a local suggestion. No issuer API controls sound, time on screen, dwell or re-entry. A date restriction would narrow store availability. Beacons require real hardware.
* **Google Wallet REST v1 on Android.** [Loyalty notification rules](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications) support `merchantLocations` on class and object (ten each). The [object](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject) reflects shared locations via `classReference`. Duplicating locations on each object adds no documented reliability benefit. Use a class for shared locations, a saved active object for consented individual messages and the same balance field for real transactions. Google controls nearby distance, dwell, wording and dismissal after departure. There is no radius parameter. `TEXT_AND_NOTIFY` asks Google to show an issuer message. `notifyPreference: notifyOnUpdate` applies only to that eligible field update. Google controls the push wording. The [text module](https://developers.google.com/wallet/reference/rest/v1/TextModuleData) on the individual card carries the localized amount, reward and new balance. No channel, sound, vibration or wake control is exposed to the issuer.
* **Other evidence.** [PassKit's comparison](https://help.passkit.com/en/articles/12441270-gps-location-notifications-google-wallet-vs-apple-wallet), [Airship triggers](https://www.airship.com/docs/guides/wallet/user-guide/notifications/triggers/), [WalletThat](https://www.walletthat.com/help/pass-notifications/) and [Loopy Loyalty](https://docs.loopyloyalty.com/en/articles/984908-how-push-messages-work) describe location suggestions and pass changes. [Historical PassKit issue](https://github.com/alexandercerutti/passkit-generator/issues/53), [developer discussion](https://stackoverflow.com/questions/53532114/passbook-wallet-how-are-notification-warnings-working) and [public demo material](https://passkit.com/downloads/doc/mobile-wallet-101.pdf) do not establish current device behavior. No competitor card was installed. No app, new permission, paid provider or device workaround was added.

The worker uses HTTP/2 with the existing pass certificate, pass type as topic and production APNs endpoint. No application alert push type or priority override was added. Neither changes the Wallet refresh contract. [APNs request headers](https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns) address transport and scheduling. They do not grant the issuer control of the Wallet app.

#### Delivery interpretation

The merchant allowance remains three campaigns per business day for the two test merchants. Marketing, birthdays and reward-eligibility campaigns still require consent, active coverage and provider eligibility. Balance changes do not consume a campaign. Google documents up to three push messages and three push-triggering updates per pass in 24 hours and may throttle further. Do not count on six presentations. The existing campaign ledger guards messages. A rolling Redis reservation guards updates, including uncertain requests. A specific notification quota rejection allows a silent balance PATCH after a fresh revision check. General rate limits retain backoff. Do not replay an ambiguous message submission or purge old messages to evade capacity limits. The ten-message storage limit is separate. Apple publishes no equivalent guaranteed alert allocation. Preserve local rate limits.

Owner notification settings show the API's balance request configuration. Both flags default off. Compare worker and API values below. The Super Admin console cannot override those process settings. The latest committed nonzero movement supplies the copy. The recorded language wins, with Wallet localization for older records. Updates can coalesce. If several changes occur before a pull or sync, the card shows the current balance and describes the latest movement. No intermediate balance is replayed. A net unchanged number may generate no field alert. An accepted campaign means a refresh was accepted or the Google message was observed on the object. Device delivery and audible presentation are unknown.

#### Read-only production check for December 29

Read-only Google API observations on December 30, 2026 are shown in Asia/Hebron time. Both classes were approved. Each returned one valid location, inherited unchanged by all associated objects. Each object was active with zero object-level locations. No Google message had an end time. The display start is a provider field, independent of Android notification presentation.

| Merchant | Objects currently saved / active | December 29 display starts for TEXT_AND_NOTIFY |
|---|---|---|
| esspreso | 1 / 2 | 21:50:30 and 21:52:05 on the currently saved object, 22:01:42 on the other |
| vanilla | 0 / 5 | 21:28:52, 21:30:27 and 21:32:33 on one object |

Current save flags cannot identify a specific handset or establish the historical save state. Compare the campaign start, provider acceptance and message display interval with the device notification history. The third Vanilla message reaches the documented three-message threshold within 24 hours for that object. It does not prove a quota rejection or delay.

On the VPS, run this directly against existing containers. The two-hour window is in Asia/Hebron. Worker logs are platform-wide. Use the grouped database results for merchant attribution. A missing log line may reflect retention or a previous container.

```bash
for service in api wallet-worker; do
  container="loyaltysaas-prod-${service}-1"
  docker logs --since '2026-12-29T21:00:00+02:00' --until '2026-12-29T23:00:00+02:00' "$container" 2>&1 |
  python3 -c '
import collections,json,re,sys
counts=collections.Counter()
for line in sys.stdin:
    try: row=json.loads(line)
    except ValueError: continue
    if not isinstance(row,dict): continue
    event=str(row.get("event",""))
    if not re.fullmatch(r"(wallet|marketing|google|apple)_[a-z_]{1,64}",event): continue
    reason=str(row.get("reason") or row.get("error") or "")
    counts[event,reason if re.fullmatch(r"[A-Za-z_]{1,64}",reason) else "-"]+=1
for key,n in counts.most_common(30): print(*key,n)'
done

docker exec -i loyaltysaas-prod-api-1 python - <<'PY'
import asyncio
from sqlalchemy import text
from app.db.database import SessionLocal
async def check():
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        rows = await db.execute(text("""
        SELECT m.slug, to_char(c.started_at AT TIME ZONE 'Asia/Hebron','HH24:MI:SS') AS started,
          to_char(r.accepted_at AT TIME ZONE 'Asia/Hebron','HH24:MI:SS') AS accepted,
          r.google_status, CASE WHEN r.last_error ~ '^[A-Z_]{1,64}$' THEN r.last_error END AS reason,
          r.attempt_count, count(*) AS recipients
        FROM marketing_campaigns c JOIN merchants m ON m.id=c.merchant_id
        JOIN marketing_campaign_recipients r ON r.campaign_id=c.id AND r.merchant_id=m.id
        WHERE m.slug IN ('esspreso','vanilla') AND r.google_status IS NOT NULL
        AND c.started_at BETWEEN '2026-12-29 21:00+02' AND '2026-12-29 23:00+02'
        GROUP BY 1,2,3,4,5,6 ORDER BY 2 LIMIT 30
        """))
        for row in rows: print(dict(row._mapping))
try: asyncio.run(check())
except Exception as e: print(type(e).__name__)
PY
```

#### Physical acceptance checklist

Record a separate result per row for both iPhone and Samsung. Keep a blank when no observation is possible.

| Test | Device and versions | Settings and quota | Action / accepted / first visible / opened | Locked / closed | Sound / vibration / wake | Content / balance / distance |
|---|---|---|---|---|---|---|
| Consented promotion | | | | | | |
| Points earned | | | | | | |
| Stamps earned | | | | | | |
| Reward redeemed with points | | | | | | |
| Reward redeemed with stamps | | | | | | |
| Proximity approach, exit and re-entry | | | | | | |

1. After an authorized rollout, record release, merchant, branch, device model, iOS or Android/One UI version, Wallet and Play services versions, language and network. Verify the intended card and Google account, automatic updates, allowed notifications, lock-screen visibility, sound volume, haptics, Focus/Do Not Disturb and Apple Watch routing. On iPhone check Suggest on Lock Screen and Location Services. On Samsung check [Wallet controls](https://support.google.com/wallet/answer/14775537), precise Always location, location accuracy, [Play services](https://support.google.com/android/answer/13136019), [notification categories](https://www.samsung.com/us/support/answer/ANS10002521/) set to Alert with sound if available, background data and [sleeping app restrictions](https://www.samsung.com/us/support/troubleshoot/TSG10001486/). Compare the current configuration first and then one permission change at a time.
2. Use authorized test accounts on both phones. Leave Wallet closed normally, screen locked, with connectivity. Record Asia/Hebron times for merchant action, worker start, provider acceptance, alert and first app opening. Record sound, vibration, wake, lock-screen presentation, notification history, pass details and whether opening Wallet was required separately. Never record codes, signed links or customer details.
3. On each provider test one real points earn, stamp earn and redemption in each program in separate quota windows as necessary. Exercise owner and employee roles and both languages. Check the amount, actual reward name, current balance, stamp art and stable identity. Verify a duplicate submit and a zero earn cause no new alert. With separate authorization and remaining quota, test one consented promotion and verify only one provider message per card. Compare with a revoked-consent control. Do not activate recurring campaigns for diagnosis.
4. At each location, verify the saved pass and coordinates first. Start well beyond 500 m. With Wallet closed, approach the branch, pause outside and inside, record first presentation distance, dwell, persistence and removal after departure. Leave fully and re-enter. Repeat for each merchant on each phone. Compare the same Google card on another supported device if possible. Separate notification history from in-app message display. Provider timestamps alone cannot measure device latency.

### Task 06.01.3 notification diagnosis and acceptance

The reported production test verified installation on iPhone and Samsung, Apple promotional screen wake and Apple lock-screen proximity. The test did not establish audible Apple delivery or Google promotional and proximity delivery. A subsequent read-only Google check found one valid location on Vanilla's approved class and zero provider-reported saved cards among three sampled objects. Use the stored campaign recipient reasons to diagnose the earlier skips. If the local saved flag is stale, audience review can recheck a bounded set of eligible cards. Delivery always rechecks Google on the existing object before Add Message.

The historical campaign check below prints only grouped Google outcomes and stored reason codes. Set the exact merchant slug and campaign name before running it.

```bash
docker exec -i loyaltysaas-prod-api-1 python - <<'PY'
import asyncio
import json
import re

from sqlalchemy import text

from app.db.database import SessionLocal

async def main():
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        result = await db.execute(text("""
            WITH selected AS (
                SELECT c.id, c.merchant_id
                FROM marketing_campaigns c JOIN merchants m ON m.id = c.merchant_id
                WHERE m.slug = :slug AND :campaign IN (c.name, c.title, c.title_en)
                ORDER BY c.created_at DESC, c.id DESC LIMIT 1
            )
            SELECT r.google_status AS status, r.last_error AS reason,
                   r.attempt_count AS attempts, count(*) AS recipients
            FROM selected s JOIN marketing_campaign_recipients r
              ON r.campaign_id = s.id AND r.merchant_id = s.merchant_id
            WHERE r.google_status IS NOT NULL
            GROUP BY r.google_status, r.last_error, r.attempt_count
            ORDER BY 1, 2, 3
        """), {"slug": "vanilla", "campaign": "Miss you"})
        print(json.dumps([
            {**row, "reason": row["reason"] if re.fullmatch(
                r"[A-Z][A-Z_]{0,62}", row["reason"] or ""
            ) else None}
            for row in result.mappings()
        ]))

try:
    asyncio.run(main())
except Exception as exc:
    print(json.dumps({"diagnostic_error": type(exc).__name__}))
PY
```

To confirm the Apple pass distance actually configured for a merchant, run this read-only query with the merchant slug in the production API container. It exposes counts and distances without branch or customer identifiers.

```bash
docker exec -i loyaltysaas-prod-api-1 python - <<'PY'
import asyncio
import json
from sqlalchemy import text
from app.db.database import SessionLocal
from app.features.merchants.model import Merchant
from app.features.wallet.proximity import apple_relevance, pass_locations
from sqlalchemy import select

async def main():
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        row = (await db.execute(select(
            pass_locations(Merchant.id).label("apple"),
            pass_locations(Merchant.id, google=True).label("google"),
        ).where(Merchant.slug == "vanilla"))).one_or_none()
        if row is None:
            print(json.dumps({"merchant_found": False}))
            return
        print(json.dumps({
            "apple_locations": len(row.apple or ()),
            "apple_configured_limits_m": sorted({item["radius"] or 100 for item in row.apple or ()}),
            "apple_pass_maximum_m": apple_relevance(row.apple, "Merchant").get("maxDistance"),
            "google_locations": len(row.google or ()),
        }))

try:
    asyncio.run(main())
except Exception as exc:
    print(json.dumps({"diagnostic_error": type(exc).__name__}))
PY
```

| Notification | Apple Wallet | Google Wallet |
|---|---|---|
| Promotions, manual birthday, automatic birthday, reward eligibility | APNs prompts the registered device to fetch the signed pass. A changed offer field carries the eligible campaign message. | `TEXT_AND_NOTIFY` adds a message to the existing saved pass and asks Wallet to present a notification, subject to permissions and per-pass limits. |
| Balance change | Uses the supported pass-field change message after a real balance change when enabled. | Uses the supported loyalty balance update field with `notifyOnUpdate` when enabled. |
| Proximity | The signed pass provides up to 10 locations and localized relevance text. The pass maximum uses the lowest included branch radius and the platform applies its own smaller limit if applicable. The application default is 100 m. A merchant owner can request a 200–300 m maximum for a controlled test through the authorized branch API. Measure actual presentation on the device. | `merchantLocations` is supported on the class or object. Google selects the distance, dwell time, duration and wording. Nearby notifications require precise Always Allow location access and Wallet notifications. Google describes a dismissible notification that goes away after leaving the location. |

Apple's pass-update push payload is an empty JSON object. Neither Wallet integration exposes issuer controls for audible sound, haptics, visibility priority, screen wake, or Notification Center history. Exercise the same authorized campaign with the screen locked and Silent Mode and Focus disabled, then repeat with normal device preferences. Record sound, vibration, lock-screen visibility, wake and history separately from provider acceptance. Repeat approach, departure and reapproach on each physical device. [Apple pass updates](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes) · [Apple Wallet settings](https://support.apple.com/guide/iphone/change-wallet-apple-pay-settings-iphf8b1fc01e/ios) · [Google Wallet notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications)

New campaign recipients use the language recorded with their marketing consent at campaign start. The stored snapshot is shared by Apple and Google across retries. Older recipient rows keep their existing localization behavior. Balance labels and proximity continue to use supported Wallet/device localization. For acceptance, enroll a consenting Arabic and English customer, send the same approved test content from each merchant interface language, and verify each customer receives consistent content.

Apply migration `0025_wallet_experience` before switching the API and Wallet worker to this release. It adds the optional birthday titles and campaign language snapshot and queues existing stamp artwork refreshes through the current deduplicated queues. A downgrade is blocked once new values have been recorded.

Check an eight-position stamp design with a selected product icon and a custom upload on the saved iPhone and Samsung cards. Confirm four positions per row, product artwork on the actual provider image, and an unchanged pass/object identity after earning, redemption and a design edit. Then record an ineligible-product purchase with a positive amount, verify zero stamps and no balance or reward notification, reverse the purchase, and verify the per-currency totals. Test a mixed basket separately. In Campaigns, confirm the recurring birthday card shows Enabled or Paused, the next daily check and the prior campaign outcome. Use authorized fixture birthdays and verify a second worker run does not duplicate the same occasion.

Apply migration `0023_wallet_promotion_channels` and runtime grants through the established deployment procedure. Keep `APPLE_PROMOTIONAL_DELIVERY_ENABLED` and `GOOGLE_PROMOTIONAL_DELIVERY_ENABLED` disabled until you have authorized a controlled test. Apple campaign delivery also needs the existing signing certificate, registered device, and APNs worker. Google needs an approved class, publishing access or a permitted test account, and a provider-reported saved card. [Apple loyalty offers](https://developer.apple.com/wallet/loyalty-passes/) · [Google Publishing Access](https://developers.google.com/wallet/retail/loyalty-cards/getting-started/request-publishing-access)

Apply `0024_wallet_notification_title` before starting a release that reads branch notification titles. The title defaults to the merchant name. A configured title supplies the English organization name and the bilingual balance-change copy in Apple passes. The operating system chooses the rendered notification header. Campaigns retain their own localized subject and content. [Apple pass fields](https://developer.apple.com/documentation/walletpasses/pass)

For an explicitly authorized campaign test, enable the intended provider's promotional flag through the existing production environment for both API and worker. Compare both effective settings with the read-only checks above. Confirm that merchant marketing is enabled and the preview counts at least one consenting, covered recipient with the required installed or saved card. Send to the selected test customer, inspect provider-specific history, and record visible presentation on the device separately. Recheck consent withdrawal and restore the gates to their agreed production values after the controlled test.

Use separate points and stamp customers, or a merchant with zero balances across all branches to verify a unit switch. On the same saved card, verify owner and employee earning, redemption, branding changes, and a switch after the balance returns to zero. In stamps mode check the signed Apple strip and the Google object hero. Both use the configured preset icons or uploaded image and keep the actual balance in the native balance field. Test an original merchant class and, where approved, a branch class for a new card. [Apple pass updates](https://developer.apple.com/documentation/walletpasses/adding-a-web-service-to-update-passes) · [Google loyalty object fields](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject)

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


## Flexible voucher release preflight

Before deploying revision `0027_one_active_reward`, check whether the production database already contains multiple active rewards for the same merchant. This query returns only the number of affected merchants and the largest conflict. It reads no customer data.

```bash
docker exec -i loyaltysaas-prod-api-1 python - <<'PY'
import asyncio
from sqlalchemy import text
from app.db.database import SessionLocal

async def check():
    async with SessionLocal.begin() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        count, largest = (await db.execute(text(
            "SELECT count(*), coalesce(max(active_count), 0) FROM "
            "(SELECT count(*) AS active_count FROM rewards WHERE is_active "
            "GROUP BY merchant_id HAVING count(*) > 1) conflicts"
        ))).one()
        print("merchants_with_conflicts", count, "largest_conflict", largest)

asyncio.run(check())
PY
```

If the count is positive, pause this release. Ask each affected owner which reward should remain active. With explicit authorization, deactivate the other offers through the current reward editor. Keep their identifiers and transaction history. Repeat the check before applying the migration. The migration aborts if any conflict remains. It queues refreshes for existing active points vouchers when the constraint is installed.

Point balances remain integers. Voucher value is rounded down to a whole currency unit. The points charged for a chosen whole amount are rounded up. The receipt's reward snapshot stores the chosen value, currency and original rate. Program changes can leave a reward in the activation slot even when its program is inactive. The owner can replace it explicitly when activating a reward for the new program.

After authorized deployment, check the same customer and branch in Quick Customer Service, the browser card and both installed Wallet cards. Confirm a partial voucher, check the actual amount and remaining points, and verify the two providers update the existing card. Repeat with an active reward rate change and check that it refreshes the displayed voucher value without issuing a balance alert.


## Customer reactivation release

Apply migration `0028_reactivation` and the existing runtime grants before rolling out matching API, UI and Wallet worker revisions. Existing merchants have no reactivation schedule. An owner must explicitly enable it. Existing birthday settings and history stay in place.

Reactivation uses Asia/Hebron calendar dates and the last effective earning visit, including recorded purchases that earned zero stamps. For customers with no qualifying visits, it uses registration. Manual awards without a positive recorded purchase do not count for this automation. Each daily run selects up to 500 eligible customers. A known skip moves that customer behind candidates waiting longer, so repeatedly unsaved cards cannot fill the batch every day. A new visit starts a new cycle. Birthday and reactivation workers skip merchants locked by another transaction and can process the next due merchant. Backlogs may span several daily runs, subject to consent, coverage, Wallet availability and quotas.

A unique recipient index reserves the visit cycle across both providers. Acceptance, a staged Apple offer or an uncertain outcome keeps that reservation. If both providers skip without any offer being staged, the next run may recheck eligibility. A genuine return changes the cycle. Editing settings or toggling automation leaves prior delivery history intact.

After an authorized rollout, verify the schedule in a consented test merchant, both providers' per-recipient statuses and actual device receipt if available. Include a customer who returns before delivery and confirm that the birthday schedule still sends independently. Record provider acceptance and device presentation separately.

## Per-customer proximity preference

Apply migration `0029_customer_proximity` before rolling out matching API, UI and Wallet worker revisions. Existing and newly registered customers start with proximity enabled. Staff can change the preference from customer details using the existing customer update permission and live coverage checks. The downgrade refuses to discard saved opt-outs.

An Apple update removes the pass's `locations` and `maxDistance` when disabled. Re-enabling uses the current eligible locations, including covered approach locations. The existing pass serial and authentication token remain valid. The setting applies at issuance for customers without a pass and when a device registers later. It does not change consent, points, stamps, rewards, or marketing eligibility. APNs requests Wallet to fetch the revised pass. A processed job does not prove that a device applied it. Failed jobs use the existing Wallet operations and retry flow.

Google Wallet treats nearby locations on a loyalty class and its objects as independent sources. The current class retains up to ten locations and an object may carry additional locations. Google does not document an object-level override for class locations, or guarantee saved-card continuity and rollback after class reassignment. The preference therefore leaves Google class and object payloads unchanged. An object-only design would need proof that every affected card retains the relevant locations under the ten-location object limit. A class reassignment would need explicit Google confirmation for existing installations and a separately authorized migration with an isolated device trial. [Nearby notifications](https://developers.google.com/wallet/retail/loyalty-cards/use-cases/trigger-push-notifications) · [Loyalty object schema](https://developers.google.com/wallet/reference/rest/v1/loyaltyobject)

After an authorized rollout, use two consented test customers under the same merchant and install both Apple passes before changing the setting. Toggle only the first customer, confirm that their APNs job completes and their device retrieves the signed pass with the same serial and no proximity locations. Confirm the second pass still has its current eligible locations. Leave and re-enter the eligible area with notifications and location access enabled, recording device presentation separately from pass retrieval. Wallet and the operating system control location detection, notification timing, and caching. Re-enable and repeat without reinstalling. Also verify new issuance while disabled, points and stamps earning and redemption, reward alerts, and manual, birthday and reactivation campaign eligibility.

Once Google confirms a safe approach and it is separately authorized, repeat the two-customer scenario on existing Google cards in a test issuer scope. Verify class and object identity, available locations, and card continuity before checking device alerts after re-entry. Keep provider acceptance, object synchronization, and physical presentation as separate results.
