import hashlib
import json
import ssl
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography import x509
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import NameOID
from PIL import Image, ImageDraw, ImageOps

from app.core.config import Settings, settings
from app.features.loyalty.model import (
    EarningMode,
    LoyaltySettings,
    ProgramType,
    RoundingMode,
)
from app.features.wallet.activity import Activity
from app.features.wallet.stamp_artwork import stamp_artwork


@dataclass(frozen=True)
class Credentials:
    certificate: x509.Certificate
    intermediate: x509.Certificate
    private_key: RSAPrivateKey = field(repr=False)
    cipher: Fernet = field(repr=False)

    def encrypt_token(self, serial: str, token: str) -> str:
        return self.cipher.encrypt(f"{serial}:{token}".encode("ascii")).decode("ascii")

    def decrypt_token(self, serial: str, ciphertext: str) -> str:
        prefix, _, token = (
            self.cipher.decrypt(ciphertext.encode("ascii"))
            .decode("ascii")
            .partition(":")
        )
        if prefix != serial or len(token) != 43:
            raise InvalidToken
        return token


def load_credentials(config: Settings = settings) -> Credentials:
    try:
        certificate = x509.load_pem_x509_certificate(
            Path(config.APPLE_CERT_PATH or "").read_bytes()
        )
        intermediate = x509.load_pem_x509_certificate(
            Path(config.APPLE_WWDR_CERT_PATH or "").read_bytes()
        )
        root = x509.load_pem_x509_certificate(
            Path(config.APPLE_ROOT_CERT_PATH or "").read_bytes()
        )
        key = serialization.load_pem_private_key(
            Path(config.APPLE_KEY_PATH or "").read_bytes(), password=None
        )
        now = datetime.now(timezone.utc)
        if any(
            not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc
            for cert in (certificate, intermediate, root)
        ):
            raise ValueError
        certificate.verify_directly_issued_by(intermediate)
        intermediate.verify_directly_issued_by(root)
        # The configured root is the trust anchor. Apple's legacy root uses
        # SHA-1 for its self-signature, which isn't part of this chain check.
        if root.subject != root.issuer or not all(
            ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
            for ca in (root, intermediate)
        ):
            raise ValueError
        if (
            not isinstance(key, RSAPrivateKey)
            or key.key_size < 2048
            or key.public_key() != certificate.public_key()
        ):
            raise ValueError
        if (
            certificate.subject.get_attributes_for_oid(NameOID.USER_ID)[0].value
            != config.APPLE_PASS_TYPE_ID
        ):
            raise ValueError
        if (
            certificate.subject.get_attributes_for_oid(
                NameOID.ORGANIZATIONAL_UNIT_NAME
            )[0].value
            != config.APPLE_TEAM_ID
        ):
            raise ValueError
        encryption_key = config.APPLE_TOKEN_ENCRYPTION_KEY
        if encryption_key is None:
            raise ValueError
        return Credentials(
            certificate, intermediate, key, Fernet(encryption_key.get_secret_value())
        )
    except Exception:
        raise RuntimeError("Apple Wallet credential validation failed.") from None


def apns_ssl_context(credentials: Credentials) -> ssl.SSLContext:
    context = ssl.create_default_context()
    try:
        # load_cert_chain needs a file. Only the two public certificates are written.
        with tempfile.TemporaryDirectory() as folder:
            chain = Path(folder) / "chain.pem"
            chain.write_bytes(
                credentials.certificate.public_bytes(serialization.Encoding.PEM)
                + credentials.intermediate.public_bytes(serialization.Encoding.PEM)
            )
            context.load_cert_chain(chain, settings.APPLE_KEY_PATH)
    except (OSError, ValueError):
        raise RuntimeError("Apple Wallet APNs credential validation failed.") from None
    return context


@dataclass(frozen=True)
class PassContent:
    serial: str
    encrypted_token: str = field(repr=False)
    merchant_name: str
    merchant_slug: str
    merchant_phone: str | None
    merchant_description: str | None
    customer_name: str
    points: int
    loyalty_code: str = field(repr=False)
    active: bool
    title: str
    background: str
    foreground: str
    label: str
    earning_rules: str
    logo: bytes | None = field(repr=False)
    strip: bytes | None = field(repr=False)
    relevance: dict = field(default_factory=dict)
    title_ar: str | None = None
    merchant_name_ar: str | None = None
    merchant_description_ar: str | None = None
    program_type: ProgramType = ProgramType.POINTS
    offer: dict[str, str | None] | None = None
    notification_title: dict[str, str] | None = None
    stamp_style: dict | None = None
    stamp_image: bytes | None = field(default=None, repr=False)
    earning_rules_ar: str | None = None
    activity: Activity | None = None
    voucher: dict[str, str] | None = None


def earning_rules(program: LoyaltySettings) -> str:
    stamps = program.program_type == ProgramType.STAMPS
    units = "stamps" if stamps else "points"
    if program.earning_mode == EarningMode.PURCHASE_BASED:
        rounding = {
            RoundingMode.FLOOR: "down",
            RoundingMode.ROUND: "to the nearest whole stamp (half up)"
            if stamps
            else "to the nearest point (half up)",
            RoundingMode.CEIL: "up",
        }[program.rounding_mode]
        text = (
            f"Earn {program.points_per_rule} {units} per {program.purchase_amount_per_rule.normalize():f} "
            f"{program.currency} spent. {units.capitalize()} are rounded {rounding}."
        )
    elif program.earning_mode == EarningMode.VISIT_BASED:
        text = f"Earn {program.points_per_rule} {units} per qualifying visit."
    elif program.earning_mode == EarningMode.QUANTITY_BASED:
        text = f"Earn {program.points_per_rule} {units} per qualifying purchased unit recorded by staff."
    else:
        text = f"Staff award {units} manually."
    if program.minimum_purchase_amount > 0:
        text += f" Minimum purchase {program.minimum_purchase_amount.normalize():f} {program.currency}."
    if program.maximum_points_per_transaction is not None:
        text += (
            f" Up to {program.maximum_points_per_transaction} {units} per transaction."
        )
    return text


def earning_rules_ar(program: LoyaltySettings) -> str:
    units = "أختام" if program.program_type == ProgramType.STAMPS else "نقاط"
    rate = program.points_per_rule
    if program.earning_mode == EarningMode.PURCHASE_BASED:
        amount = program.purchase_amount_per_rule.normalize()
        rounding = {
            RoundingMode.FLOOR: "إلى الأسفل",
            RoundingMode.ROUND: "إلى أقرب عدد صحيح",
            RoundingMode.CEIL: "إلى الأعلى",
        }[program.rounding_mode]
        text = f"الكسب: {rate} {units} لكل {amount:f} {program.currency} من الشراء. يُقرّب الرصيد {rounding}."
    elif program.earning_mode == EarningMode.VISIT_BASED:
        text = f"الكسب: {rate} {units} لكل زيارة مؤهلة."
    elif program.earning_mode == EarningMode.QUANTITY_BASED:
        text = f"الكسب: {rate} {units} لكل وحدة مؤهلة يسجلها الموظف."
    else:
        text = f"يمنح الموظف {units} يدويًا."
    if program.minimum_purchase_amount > 0:
        text += f" الحد الأدنى للشراء {program.minimum_purchase_amount.normalize():f} {program.currency}."
    if program.maximum_points_per_transaction is not None:
        text += f" الحد الأقصى لكل معاملة {program.maximum_points_per_transaction}."
    return text


def _rgb(value: str) -> str:
    red, green, blue = (int(value[offset : offset + 2], 16) for offset in (1, 3, 5))
    return f"rgb({red}, {green}, {blue})"


def _metadata(
    content: PassContent,
    credentials: Credentials,
    translations: dict[str, dict[str, str]],
) -> dict:
    def localized(field: str, english: str, arabic: str | None) -> str:
        if arabic is None:
            return english
        key = f"wallet.{field}"
        translations["en"][key] = english
        translations["ar"][key] = arabic
        return key

    title = localized("card_title", content.title, content.title_ar)
    merchant = content.merchant_name
    if content.merchant_name_ar:
        translations["ar"][merchant] = content.merchant_name_ar
    barcode = {
        "format": "PKBarcodeFormatQR",
        "message": content.loyalty_code,
        "messageEncoding": "iso-8859-1",
        "altText": content.loyalty_code,
    }
    stamps = content.program_type == ProgramType.STAMPS
    source = content.notification_title or {
        "en": content.merchant_name,
        "ar": content.merchant_name_ar or content.merchant_name,
    }
    points = {
        "key": "points",
        "label": localized("stamps", "Stamps", "الأختام")
        if stamps
        else localized("points", "Points", "النقاط"),
        "value": content.points,
    }
    if content.active and settings.APPLE_WALLET_BALANCE_NOTIFICATIONS:
        points["changeMessage"] = localized(
            "balance_changed",
            content.activity.change_message(source, "en")
            if content.activity
            else f"{source['en'].replace('%', '%%')}: Your loyalty balance is now %@ {'stamps' if stamps else 'points'}.",
            content.activity.change_message(source, "ar")
            if content.activity
            else f"{source['ar'].replace('%', '%%')}: رصيد الولاء الآن %@ {'ختم' if stamps else 'نقطة'}.",
        )
    fields = {
        "headerFields": [points],
        "primaryFields": []
        if stamps and content.active
        else [{"key": "title", "value": title}],
        "secondaryFields": [
            {
                "key": "customer",
                "label": localized("member", "Member", "العضو"),
                "value": content.customer_name,
            }
        ],
        "auxiliaryFields": []
        if content.active
        else [
            {
                "key": "status",
                "label": localized("status", "Status", "الحالة"),
                "value": localized("inactive", "Inactive", "غير نشطة"),
            }
        ],
        "backFields": [
            {
                "key": "merchant",
                "label": localized("merchant_label", "Merchant", "التاجر"),
                "value": merchant,
            }
        ],
    }
    if stamps and content.active:
        fields["secondaryFields"].insert(0, {"key": "title", "value": title})
    rewards_url = (
        f"{settings.PUBLIC_BASE_URL.rstrip('/')}/rewards/{content.merchant_slug}"
    )
    for key, label, label_ar, value in (
        ("phone", "Phone", "الهاتف", content.merchant_phone),
        ("description", "About", "نبذة", content.merchant_description),
        (
            "rules",
            "Earning stamps" if stamps else "Earning points",
            "كسب الأختام" if stamps else "كسب النقاط",
            content.earning_rules,
        ),
        ("rewards", "Rewards", "المكافآت", rewards_url),
    ):
        if value:
            if key == "description":
                value = localized(
                    "merchant_description", value, content.merchant_description_ar
                )
            elif key == "rules":
                value = localized("earning_rules", value, content.earning_rules_ar)
            field = {
                "key": key,
                "label": localized(f"{key}_label", label, label_ar),
                "value": value,
            }
            if key == "rewards":
                url = escape(value, quote=True)
                link = f'<a href="{url}">View rewards</a>'
                field["attributedValue"] = link
                translations["en"][link] = link
                translations["ar"][link] = f'<a href="{url}">عرض المكافآت</a>'
            fields["backFields"].append(field)
    if content.active and content.offer:
        offer = content.offer
        message = f"{offer['title']}\n{offer['message']}"
        arabic = (
            f"{offer['title_ar']}\n{offer['message_ar']}"
            if offer["title_ar"] and offer["message_ar"]
            else None
        )
        if offer.get("language") == "ar" and arabic:
            message = arabic
        elif offer.get("language") is None and arabic:
            translations["ar"][message] = arabic
        fields["backFields"].append(
            {
                "key": "loyalty-offer",
                "label": localized("offer", "Loyalty update", "تحديث الولاء"),
                "value": message,
                "changeMessage": "%@",
            }
        )
        if offer["link"]:
            fields["backFields"].append(
                {
                    "key": "offer-link",
                    "label": localized("offer_link", "Offer details", "تفاصيل العرض"),
                    "value": offer["link"],
                }
            )
    if content.active and content.voucher:
        fields["backFields"].append(
            {
                "key": "voucher-balance",
                "label": localized(
                    "voucher_balance",
                    "Available shopping voucher",
                    "قسيمة شرائية متاحة",
                ),
                "value": f"{content.voucher['amount']} {content.voucher['currency']}",
            }
        )
    relevance = dict(content.relevance) if content.active else {}
    if "locations" in relevance:
        fallback = f"{merchant} is nearby."
        if any(
            location["relevantText"] == fallback and not location.get("message_ar")
            for location in relevance["locations"]
        ):
            translations["ar"][fallback] = (
                f"{content.merchant_name_ar or merchant} بالقرب منك."
            )
        relevance["locations"] = [
            {
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "relevantText": localized(
                    f"nearby.{index}",
                    location["relevantText"],
                    location.get("message_ar"),
                ),
            }
            for index, location in enumerate(relevance["locations"])
        ]
    return {
        "formatVersion": 1,
        "passTypeIdentifier": settings.APPLE_PASS_TYPE_ID,
        "teamIdentifier": settings.APPLE_TEAM_ID,
        "serialNumber": content.serial,
        "authenticationToken": credentials.decrypt_token(
            content.serial, content.encrypted_token
        ),
        "webServiceURL": settings.APPLE_WEB_SERVICE_URL.rstrip("/"),
        "organizationName": source["en"],
        "description": content.title,
        "logoText": merchant,
        "backgroundColor": _rgb(content.background),
        "foregroundColor": _rgb(content.foreground),
        "labelColor": _rgb(content.label),
        "suppressHeaderDarkening": True,
        "voided": not content.active,
        "storeCard": fields,
        "barcode": barcode,
        "barcodes": [barcode],
        **relevance,
    }


def _default_icon(background: str, foreground: str) -> Image.Image:
    icon = Image.new("RGBA", (87, 87), background)
    draw = ImageDraw.Draw(icon)
    draw.rounded_rectangle((12, 23, 75, 64), radius=7, outline=foreground, width=5)
    draw.line((15, 37, 72, 37), fill=foreground, width=5)
    return icon


def _decode_asset(raw: bytes | None) -> Image.Image | None:
    if raw is None:
        return None
    try:
        with Image.open(BytesIO(raw), formats=("PNG",)) as image:
            if max(image.size) > 4096 or image.width * image.height > 16_000_000:
                return None
            clean = image.convert("RGBA")
            return clean if clean.getbbox() else None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _assets(content: PassContent) -> dict[str, bytes]:
    logo = _decode_asset(content.logo)
    strip = _decode_asset(content.strip)
    stamps = content.program_type == ProgramType.STAMPS and content.active
    stamp = _decode_asset(content.stamp_image) if stamps else None
    icon = (
        logo
        if logo and max(logo.size) <= 20 * min(logo.size)
        else _default_icon(content.background, content.foreground)
    )
    images = {}
    for scale in (1, 2, 3):
        suffix = "" if scale == 1 else f"@{scale}x"
        assets = {
            "icon": ImageOps.pad(
                icon, (29 * scale, 29 * scale), Image.Resampling.LANCZOS
            )
        }
        if logo and max(logo.size) <= 20 * min(logo.size):
            assets["logo"] = ImageOps.contain(
                logo, (160 * scale, 50 * scale), Image.Resampling.LANCZOS
            )
        if stamps:
            assets["strip"] = stamp_artwork(
                (375 * scale, 123 * scale),
                content.background,
                content.stamp_style,
                content.points,
                stamp,
            )
        elif strip:
            assets["strip"] = ImageOps.fit(
                strip, (375 * scale, 123 * scale), Image.Resampling.LANCZOS
            )
        for name, image in assets.items():
            png = BytesIO()
            image.save(png, format="PNG")
            images[f"{name}{suffix}.png"] = png.getvalue()
    return images


def sign_pass(content: PassContent, credentials: Credentials) -> bytes:
    translations: dict[str, dict[str, str]] = {"en": {}, "ar": {}}
    metadata = _metadata(content, credentials, translations)
    files = {"pass.json": json.dumps(metadata, ensure_ascii=False).encode("utf-8")}
    for language, values in translations.items():
        if values:
            strings = "\n".join(
                f"{json.dumps(key)} = {json.dumps(value, ensure_ascii=False)};"
                for key, value in values.items()
            )
            files[f"{language}.lproj/pass.strings"] = strings.encode("utf-16")
    files.update(_assets(content))
    manifest = json.dumps(
        {
            name: hashlib.sha1(data, usedforsecurity=False).hexdigest()
            for name, data in files.items()
        }
    ).encode()
    signature = (
        pkcs7.PKCS7SignatureBuilder()
        .set_data(manifest)
        .add_signer(credentials.certificate, credentials.private_key, hashes.SHA256())
        .add_certificate(credentials.intermediate)
        .sign(
            serialization.Encoding.DER,
            [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary],
        )
    )
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
        for name, payload in files.items():
            package.writestr(name, payload)
        package.writestr("manifest.json", manifest)
        package.writestr("signature", signature)
    return buffer.getvalue()
