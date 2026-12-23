from datetime import datetime
from io import BytesIO
from pathlib import Path
from unicodedata import category
from uuid import UUID

from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont, features
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.business_time import BUSINESS_ZONE
from app.core.config import settings
from app.features.merchants.model import Merchant
from app.features.subscriptions.model import Payment, Subscription
from app.features.subscriptions.schema import PaymentView

ASSETS = Path(__file__).with_name("receipt_assets")
OPERATIONS = {
    "NEW_SUBSCRIPTION": ("New subscription", "اشتراك جديد"),
    "RENEWAL": ("Renewal", "تجديد الاشتراك"),
    "BRANCH_UPGRADE": ("Branch upgrade", "إضافة فرع للتغطية"),
}
PLANS = {"ANNUAL": ("Annual", "سنوي"), "SEMI_ANNUAL": ("Semi-annual", "نصف سنوي")}
METHODS = {"CASH": ("Cash", "نقدًا"), "BANK_TRANSFER": ("Bank transfer", "حوالة بنكية")}
INK = "#17263b"
MUTED = "#475569"
PRIMARY = "#1e3a5f"
DPI = 200


def receipt_number(payment_id: UUID) -> str:
    return f"ETA-{payment_id}"


async def receipt_data(db: AsyncSession, payment_id: UUID) -> tuple[PaymentView, dict, str, str, datetime, datetime]:
    row = (await db.execute(select(Payment, Merchant.name, Subscription.subscription_type, Subscription.starts_at,
                                   Subscription.expires_at)
                            .join(Subscription, (Subscription.id == Payment.subscription_id)
                                  & (Subscription.merchant_id == Payment.merchant_id))
                            .join(Merchant, Merchant.id == Payment.merchant_id)
                            .where(Payment.id == payment_id))).one_or_none()
    if row is None:
        raise HTTPException(404, "Subscription payment not found.")
    payment, merchant, plan, starts, expires = row
    return PaymentView.model_validate(payment), payment.pricing_snapshot.get("receipt") or {}, merchant, plan.value, starts, expires


def _business_date(value: datetime) -> str:
    return value.astimezone(BUSINESS_ZONE).date().isoformat()


def _plain(value: str) -> str:
    return "".join(ch for ch in value if category(ch) not in {"Cc", "Cf"} or ch == "\n").strip()


def render_receipt(payment: PaymentView, info: dict, current_name: str, plan: str, starts: datetime, expires: datetime) -> bytes:
    """Draw a print-resolution A4 page with Pillow's HarfBuzz/FriBidi layout."""
    image = Image.new("RGB", (1654, 2339), "white")
    draw = ImageDraw.Draw(image)
    if not features.check_feature("raqm"):
        raise RuntimeError("Receipt Arabic shaping is unavailable.")

    def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        face = "Bold" if bold else "Regular"
        return ImageFont.truetype(ASSETS / f"IBMPlexSansArabic-{face}.ttf", size, layout_engine=ImageFont.Layout.RAQM)

    title, heading, body, small = font(64, True), font(40, True), font(36), font(28)
    names = info.get("merchant") or {}
    merchant_en = names.get("name_en") or names.get("name") or current_name
    merchant_ar = names.get("name_ar")
    plan = info.get("plan") or plan
    start = _business_date(datetime.fromisoformat(info["starts_at"]) if info.get("starts_at") else starts)
    end = _business_date(datetime.fromisoformat(info["expires_at"]) if info.get("expires_at") else expires)
    plan_en, plan_ar = PLANS[plan]
    operation_en, operation_ar = OPERATIONS[payment.payment_type]
    method_en, method_ar = METHODS[payment.payment_method]

    def paint(x: int, y: int, value: str, face: ImageFont.FreeTypeFont, *, rtl: bool = False,
              color: str = INK) -> None:
        draw.text((x, y), value, font=face, fill=color, anchor="rt" if rtl else "lt",
                  direction="rtl" if rtl else "ltr", language="ar" if rtl else "en")

    def wrap(value: str, face: ImageFont.FreeTypeFont, width: int, limit: int, *, rtl: bool = False) -> list[str]:
        direction = "rtl" if rtl else "ltr"
        lines: list[str] = []
        for paragraph in _plain(value).splitlines():
            line = ""
            for word in paragraph.split():
                candidate = f"{line} {word}" if line else word
                if draw.textlength(candidate, font=face, direction=direction) <= width:
                    line = candidate
                    continue
                if line:
                    lines.append(line)
                line = word
                if draw.textlength(line, font=face, direction=direction) > width:
                    while draw.textlength(line + "…", font=face, direction=direction) > width:
                        line = line[:-1]
                    line += "…"
            if line:
                lines.append(line)
        if len(lines) > limit:
            lines = lines[:limit]
            last = lines[-1]
            while draw.textlength(last + "…", font=face, direction=direction) > width:
                last = last[:-1]
            lines[-1] = last + "…"
        return lines

    left, right = 120, 1534
    with Image.open(ASSETS / "eta.png") as asset:
        mark = asset.convert("RGBA")
        mark.thumbnail((108, 108))
        image.paste(mark, (left, 109), mark)
    paint(251, 114, _plain(settings.RECEIPT_COMPANY_NAME), heading, color=PRIMARY)
    paint(251, 176, settings.RECEIPT_COMPANY_WEBSITE, small, color=MUTED)
    paint(right - 470, 114, settings.RECEIPT_COMPANY_EMAIL, small, color=MUTED)
    paint(right - 470, 170, settings.RECEIPT_COMPANY_PHONE, small, color=MUTED)
    draw.line((left, 253, right, 253), fill="#cbd5e1", width=3)
    paint(left, 323, "Payment Receipt", title, color=PRIMARY)
    paint(right, 323, "إيصال دفع", title, rtl=True, color=PRIMARY)
    paint(left, 426, receipt_number(payment.id), small, color=MUTED)

    def row(y: int, en: str, ar: str, value: str, rtl_value: str | None = None, *, limit: int = 1) -> int:
        paint(left, y, en, small, color=MUTED)
        paint(right, y, ar, small, rtl=True, color=MUTED)
        english = wrap(value, body, 650 if rtl_value else 1370, limit)
        arabic = wrap(rtl_value, body, 650, limit, rtl=True) if rtl_value else []
        for index, line in enumerate(english):
            paint(left, y + 42 + index * 48, line, body)
        for index, line in enumerate(arabic):
            paint(right, y + 42 + index * 48, line, body, rtl=True)
        return y + 55 + max(len(english), len(arabic), 1) * 48

    y = row(515, "Merchant" if names else "Merchant (current name)",
            "التاجر" if names else "التاجر (الاسم الحالي)", merchant_en, merchant_ar, limit=2)
    y = row(y, "Operation and subscription plan", "العملية وخطة الاشتراك",
            f"{operation_en} · {plan_en}", f"{operation_ar} · {plan_ar}")
    count = payment.pricing_snapshot.get("branch_count")
    if isinstance(count, int) and count > 0:
        y = row(y, "Covered branches at payment", "الفروع المشمولة وقت الدفع", str(count))
    if branch := info.get("branch"):
        y = row(y, "Added branch", "الفرع المضاف", branch.get("name_en") or branch["name"], branch.get("name_ar"), limit=2)
    y = row(y, "Subscription coverage", "فترة تغطية الاشتراك", f"{start}   →   {end}")
    y = row(y, "Actual payment date and method", "تاريخ الدفع الفعلي وطريقة الدفع",
            f"{_business_date(payment.paid_at)}  ·  {method_en}", method_ar)
    if payment.original_amount is not None:
        y = row(y, "Original amount", "المبلغ الأصلي", f"USD {payment.original_amount:,.2f}")
        adjustment = payment.amount - payment.original_amount
        if adjustment:
            labels = ("Discount", "الخصم") if adjustment < 0 else ("Adjustment", "التعديل")
            y = row(y, *labels, f"USD {abs(adjustment):,.2f}")
    draw.rounded_rectangle((left, y, right, y + 134), radius=20, fill="#edf3fa")
    paint(left + 29, y + 24, "Amount paid", heading, color=PRIMARY)
    paint(right - 29, y + 24, "المبلغ المدفوع", heading, rtl=True, color=PRIMARY)
    paint(left + 29, y + 80, f"USD {payment.amount:,.2f}", heading, color=PRIMARY)
    if payment.notes:
        y += 178
        notes_rtl = any("\u0600" <= ch <= "\u06ff" for ch in payment.notes)
        paint(left, y, "Payment notes", small, color=MUTED)
        paint(right, y, "ملاحظات الدفع", small, rtl=True, color=MUTED)
        for index, line in enumerate(wrap(payment.notes, small, 1370, 4, rtl=notes_rtl)):
            paint(right if notes_rtl else left, y + 41 + index * 38, line, small, rtl=notes_rtl)
    draw.line((left, 2176, right, 2176), fill="#cbd5e1", width=3)
    paint(left, 2222, "Thank you for your payment.", body, color=PRIMARY)
    paint(right, 2222, "شكرًا لكم على الدفع.", body, rtl=True, color=PRIMARY)
    output = BytesIO()
    image.save(output, "PDF", resolution=DPI, quality=90, title=receipt_number(payment.id), author=_plain(settings.RECEIPT_COMPANY_NAME))
    return output.getvalue()
