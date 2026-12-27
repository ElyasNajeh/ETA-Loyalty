from asyncio import timeout
from html import escape
from typing import Literal

import httpx

from app.core.config import settings

BREVO_EMAIL_URL = "https://api.brevo.com/v3/smtp/email"
Delivery = Literal["accepted", "uncertain", "rejected"]
_COPY = {
    "en": (
        "Verify your new email address",
        "Enter this code in LoyaltySaaS to confirm your new email address.",
        "This code expires in 10 minutes. Keep it private and never share it.",
        "If you didn’t request this change, ignore this email.",
    ),
    "ar": (
        "تحقق من عنوان بريدك الإلكتروني الجديد",
        "أدخل هذا الرمز في LoyaltySaaS لتأكيد عنوان بريدك الإلكتروني الجديد.",
        "تنتهي صلاحية الرمز بعد 10 دقائق. احتفظ به لنفسك ولا تشاركه مع أي شخص.",
        "إذا لم تطلب تغيير بريدك الإلكتروني، فتجاهل هذه الرسالة.",
    ),
}


def configured() -> bool:
    return bool(
        settings.BREVO_API_KEY
        and settings.BREVO_SENDER_EMAIL
        and (settings.BREVO_LOGO_URL or settings.APP_ENV != "production")
    )


def verification_message(email: str, code: str, language: Literal["ar", "en"]) -> dict:
    heading, instructions, security, ignore = _COPY[language]
    direction, alignment = ("rtl", "right") if language == "ar" else ("ltr", "left")
    logo = (
        f'<img src="{escape(settings.BREVO_LOGO_URL, quote=True)}" alt="ETA Technology" '
        'width="64" height="64" style="display:block;border:0;border-radius:12px;margin:0 0 14px">'
        if settings.BREVO_LOGO_URL
        else ""
    )
    code = escape(code)
    html = f'''<!doctype html><html lang="{language}" dir="{direction}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;background:#f8fafc;color:#17263b;font-family:Arial,sans-serif">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc"><tr>
<td align="center" style="padding:24px 12px"><table role="presentation" width="100%" cellspacing="0"
cellpadding="0" style="max-width:540px;background:#fff;border:1px solid #dce4ee;border-radius:16px">
<tr><td dir="{direction}" align="{alignment}" style="padding:28px 24px;background:#1e3a5f;color:#fff;border-radius:15px 15px 0 0">
{logo}<strong dir="ltr" style="font-size:18px">ETA Technology</strong></td></tr>
<tr><td dir="{direction}" align="{alignment}" style="padding:26px 24px;line-height:1.7">
<h1 style="font-size:24px;line-height:1.35;margin:0 0 12px">{heading}</h1>
<p style="margin:0 0 18px">{instructions}</p>
<p align="center" dir="ltr" style="margin:0 0 20px;padding:14px 8px;background:#edf3fa;color:#1e3a5f;
font-family:monospace;font-size:30px;font-weight:bold;letter-spacing:.2em;border-radius:10px">{code}</p>
<p style="margin:0 0 8px">{security}</p><p style="margin:0;color:#475569">{ignore}</p></td></tr>
<tr><td align="center" dir="ltr" style="border-top:1px solid #dce4ee;padding:16px;color:#475569;font-size:13px">
ETA Technology · LoyaltySaaS</td></tr></table></td></tr></table></body></html>'''
    return {
        "sender": {
            "email": settings.BREVO_SENDER_EMAIL,
            "name": settings.BREVO_SENDER_NAME,
        },
        "to": [{"email": email}],
        "subject": heading,
        "htmlContent": html,
        "textContent": f"ETA Technology\n\n{heading}\n\n{instructions}\n\n{code}\n\n{security}\n{ignore}\n\nETA Technology · LoyaltySaaS",
    }


async def send_code(
    client: httpx.AsyncClient, email: str, code: str, language: Literal["ar", "en"]
) -> Delivery:
    key = settings.BREVO_API_KEY
    if not key or not configured():
        return "rejected"
    try:
        async with (
            timeout(7),
            client.stream(
                "POST",
                BREVO_EMAIL_URL,
                headers={"api-key": key.get_secret_value()},
                json=verification_message(email, code, language),
            ) as response,
        ):
            if response.status_code == 201:
                return "accepted"
            return "uncertain" if response.status_code >= 500 else "rejected"
    except (TimeoutError, httpx.RequestError):
        # A request can fail after the provider accepts it. Leave the code usable if it arrives.
        return "uncertain"
