"""
Outgoing email.

Providers, in order of preference:
1. Brevo  (BREVO_API_KEY)  - HTTPS API
2. Resend (RESEND_API_KEY) - HTTPS API
3. SMTP   (SMTP_PASSWORD)  - e.g. a Gmail app password. Render's free web services
                             block SMTP ports, so this needs a paid instance there.

The send methods are blocking: call them with `asyncio.to_thread` from async code.
"""
import html
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Optional, Tuple

import httpx

from config import settings
from services.price_utils import format_inr

TIMEOUT_SECONDS = 20


class EmailService:
    def __init__(self):
        host = (settings.smtp_host or "").strip()
        if "@" in host:
            print(f"⚠️ SMTP_HOST must be a server name, not an email address. Using smtp.gmail.com.")
            host = ""
        self.smtp_server = host or "smtp.gmail.com"
        self.smtp_port = settings.smtp_port

        self.sender_email = (settings.smtp_from or settings.email_sender_email or settings.smtp_user or "").strip()
        self.smtp_user = (settings.smtp_user or settings.email_sender_email or self.sender_email).strip()
        # Google displays app passwords in groups separated by spaces.
        self.smtp_password = (settings.smtp_password or settings.email_sender_password or "").replace(" ", "")

    @property
    def provider(self) -> Optional[str]:
        if not self.sender_email:
            return None
        if settings.brevo_api_key:
            return "brevo"
        if settings.resend_api_key:
            return "resend"
        if self.smtp_password:
            return "smtp"
        return None

    @property
    def is_configured(self) -> bool:
        return self.provider is not None

    def send(self, recipient_email: str, subject: str, body_html: str) -> Tuple[bool, Optional[str]]:
        """Returns (sent, error_message)."""
        provider = self.provider
        if not provider:
            error = "Email is not configured. Set SMTP_FROM plus BREVO_API_KEY, RESEND_API_KEY or SMTP_PASSWORD."
            print(f"❌ {error}")
            return False, error

        try:
            if provider == "brevo":
                self._send_brevo(recipient_email, subject, body_html)
            elif provider == "resend":
                self._send_resend(recipient_email, subject, body_html)
            else:
                self._send_smtp(recipient_email, subject, body_html)
        except Exception as e:
            error = f"{provider}: {e}"
            if provider == "smtp" and isinstance(e, OSError) and not isinstance(e, smtplib.SMTPException):
                error += " (could not reach the SMTP server; Render free instances block SMTP ports)"
            print(f"❌ Failed to send email: {error}")
            return False, error

        print(f"✅ Email sent via {provider}: {subject}")
        return True, None

    def _send_brevo(self, recipient: str, subject: str, body_html: str) -> None:
        self._post(
            "https://api.brevo.com/v3/smtp/email",
            {"api-key": settings.brevo_api_key},
            {
                "sender": {"name": "Griha AI", "email": self.sender_email},
                "to": [{"email": recipient}],
                "subject": subject,
                "htmlContent": body_html,
            },
        )

    def _send_resend(self, recipient: str, subject: str, body_html: str) -> None:
        self._post(
            "https://api.resend.com/emails",
            {"Authorization": f"Bearer {settings.resend_api_key}"},
            {
                "from": f"Griha AI <{self.sender_email}>",
                "to": [recipient],
                "subject": subject,
                "html": body_html,
            },
        )

    def _post(self, url: str, headers: dict, payload: dict) -> None:
        response = httpx.post(url, headers=headers, json=payload, timeout=TIMEOUT_SECONDS)
        if response.status_code >= 300:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")

    def _send_smtp(self, recipient: str, subject: str, body_html: str) -> None:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"Griha AI <{self.sender_email}>"
        msg["To"] = recipient
        msg.attach(MIMEText(body_html, "html"))

        if self.smtp_port == 465:
            server = smtplib.SMTP_SSL(self.smtp_server, self.smtp_port, timeout=TIMEOUT_SECONDS)
        else:
            server = smtplib.SMTP(self.smtp_server, self.smtp_port, timeout=TIMEOUT_SECONDS)
        with server:
            if self.smtp_port != 465:
                server.starttls()
            server.login(self.smtp_user, self.smtp_password)
            server.sendmail(self.sender_email, recipient, msg.as_string())

    def send_price_drop_alert(self, recipient_email: str, property_title: str, original_price: float, new_price: float, target_price: float, property_url: str) -> Tuple[bool, Optional[str]]:
        """Prices are in rupees."""
        safe_title = html.escape(property_title)
        body = f"""
        <html>
          <body style="font-family: Arial, sans-serif; color: #1C1C1C; background-color: #FAF8F3; padding: 20px;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #FFFFFF; border: 1px solid #E5E0D8; border-radius: 10px; overflow: hidden;">
              <div style="background-color: #C9922A; padding: 20px; text-align: center;">
                <h1 style="color: #FFFFFF; margin: 0;">Griha AI Alert</h1>
              </div>
              <div style="padding: 30px;">
                <h2 style="color: #2D5016;">Great news! Price Dropped!</h2>
                <p>The price for <strong>{safe_title}</strong> has reached your target.</p>
                <table style="width: 100%; border-collapse: collapse; margin-top: 20px; margin-bottom: 20px;">
                  <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8;"><strong>Original Price:</strong></td>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8; text-align: right;">{format_inr(original_price)}</td>
                  </tr>
                  <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8;"><strong>Your Target:</strong></td>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8; text-align: right; color: #C9922A;">{format_inr(target_price)}</td>
                  </tr>
                  <tr>
                    <td style="padding: 10px;"><strong>New Price:</strong></td>
                    <td style="padding: 10px; text-align: right; color: #27AE60; font-weight: bold; font-size: 1.2em;">{format_inr(new_price)}</td>
                  </tr>
                </table>
                <p style="text-align: center; margin-top: 30px;">
                  <a href="{html.escape(property_url)}" style="background-color: #2D5016; color: #FFFFFF; padding: 12px 24px; text-decoration: none; border-radius: 5px; font-weight: bold;">View Property</a>
                </p>
              </div>
            </div>
          </body>
        </html>
        """
        return self.send(recipient_email, f"🚨 Price Drop Alert: {property_title}", body)

    def send_visit_reminder(self, recipient_email: str, property_title: str, date: str, time_slot: str, property_url: str) -> Tuple[bool, Optional[str]]:
        safe_title = html.escape(property_title)
        body = f"""
        <html>
          <body style="font-family: Arial, sans-serif; color: #1C1C1C; background-color: #FAF8F3; padding: 20px;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #FFFFFF; border: 1px solid #E5E0D8; border-radius: 10px; overflow: hidden;">
              <div style="background-color: #2D5016; padding: 20px; text-align: center;">
                <h1 style="color: #FFFFFF; margin: 0;">Griha AI Visit Reminder</h1>
              </div>
              <div style="padding: 30px;">
                <h2 style="color: #2D5016;">Your visit is coming up!</h2>
                <p>You have a property tour scheduled for <strong>{safe_title}</strong> tomorrow.</p>
                <table style="width: 100%; border-collapse: collapse; margin-top: 20px; margin-bottom: 20px;">
                  <tr>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8;"><strong>Date:</strong></td>
                    <td style="padding: 10px; border-bottom: 1px solid #E5E0D8; text-align: right;">{html.escape(date)}</td>
                  </tr>
                  <tr>
                    <td style="padding: 10px;"><strong>Time:</strong></td>
                    <td style="padding: 10px; text-align: right; color: #C9922A; font-weight: bold;">{html.escape(time_slot)}</td>
                  </tr>
                </table>
                <p style="text-align: center; margin-top: 30px;">
                  <a href="{html.escape(property_url)}" style="background-color: #2D5016; color: #FFFFFF; padding: 12px 24px; text-decoration: none; border-radius: 5px; font-weight: bold;">View Property</a>
                </p>
              </div>
            </div>
          </body>
        </html>
        """
        return self.send(recipient_email, f"📅 Visit Reminder: {property_title} Tomorrow", body)
