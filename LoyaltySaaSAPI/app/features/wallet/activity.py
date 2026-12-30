"""Render the latest committed balance movement in the card's own snapshot."""

from dataclasses import dataclass

from sqlalchemy import func, select

from app.features.customers.model import Customer, CustomerMarketingConsent
from app.features.loyalty.model import LoyaltyTransaction, ProgramType, TransactionType


def latest_movement():
    # Zero earns do not change the pass. Never search past a reversal for an earn.
    tx = LoyaltyTransaction
    consent = CustomerMarketingConsent
    return (
        select(
            func.jsonb_build_object(
                "kind",
                tx.transaction_type,
                "unit",
                tx.program_type,
                "delta",
                tx.points_delta,
                "balance",
                tx.balance_after,
                "reward",
                tx.reward_snapshot["name"],
                "reward_en",
                tx.reward_snapshot["name_en"],
                "reward_ar",
                tx.reward_snapshot["name_ar"],
                "voucher",
                tx.reward_snapshot["redeemed_value"],
                "currency",
                tx.currency,
                "language",
                consent.language,
            )
        )
        .select_from(tx)
        .outerjoin(
            consent,
            (consent.merchant_id == tx.merchant_id)
            & (consent.customer_id == tx.customer_id),
        )
        .where(
            tx.merchant_id == Customer.merchant_id,
            tx.customer_id == Customer.id,
            tx.points_delta != 0,
        )
        .order_by(tx.created_at.desc(), tx.id.desc())
        .limit(1)
        .correlate(Customer)
        .scalar_subquery()
    )


def _quantity(count: int, stamps: bool, arabic: bool, *, balance: bool = False) -> str:
    if not arabic:
        unit = "stamp" if stamps else "point"
        return f"{count} {unit}{'' if count == 1 else 's'}"
    unit = "ختم" if stamps else "نقطة"
    if count == 1:
        return "ختم واحد" if stamps else "نقطة واحدة"
    if count == 2:
        return (
            ("ختمان" if balance else "ختمين")
            if stamps
            else ("نقطتان" if balance else "نقطتين")
        )
    if 3 <= count % 100 <= 10:
        unit = "أختام" if stamps else "نقاط"
    return f"{count} {unit}"


@dataclass(frozen=True)
class Activity:
    english: str
    arabic: str
    language: str | None
    balance: int
    stamps: bool

    def text(self, locale: str) -> str:
        arabic = (self.language or locale) == "ar"
        amount = _quantity(self.balance, self.stamps, arabic, balance=True)
        if arabic:
            return f"{self.arabic} رصيدك الحالي: {amount}."
        return f"{self.english} Balance: {amount}."

    def change_message(self, titles: dict[str, str], locale: str) -> str:
        language = self.language or locale
        if language == "ar":
            unit = "الأختام" if self.stamps else "النقاط"
            message = f"{self.arabic} رصيد {unit} الحالي"
        else:
            unit = "Stamp" if self.stamps else "Point"
            message = f"{self.english} {unit} balance"
        # The only format argument must be PassKit's new field value.
        # Lead with the transaction so long merchant titles cannot hide it in previews.
        title = titles[language].replace("%", "%%")
        return message.replace("%", "%%") + f": %@. — {title}"


def activity(row: dict | None, unit: ProgramType, balance: int) -> Activity | None:
    if not row or row["unit"] != unit or row["balance"] != balance or not row["delta"]:
        return None
    stamps = unit == ProgramType.STAMPS
    amount = abs(row["delta"])
    en = _quantity(amount, stamps, False)
    ar = _quantity(amount, stamps, True)
    if row["kind"] == TransactionType.EARN and row["delta"] > 0:
        english = f"You earned {en}!"
        arabic = f"تمت إضافة {ar} إلى رصيدك!"
    elif row["kind"] == TransactionType.REDEEM and row["delta"] < 0 and row["reward"]:
        english = (
            f"Reward redeemed: {row['reward_en'] or row['reward']}. {en} deducted."
        )
        arabic = (
            f"تم استبدال مكافأة {row['reward_ar'] or row['reward']} بنجاح! تم خصم {ar}."
        )
        if row.get("voucher"):
            value = f"{row['voucher']} {row['currency']}"
            english = f"{value} voucher. {english}"
            arabic = f"قسيمة بقيمة {value}. {arabic}"
    else:
        return None
    return Activity(english, arabic, row["language"], balance, stamps)
