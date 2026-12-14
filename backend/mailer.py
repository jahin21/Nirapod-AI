import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# Render's free plan blocks outbound SMTP (ports 25, 465 and 587), so email is sent
# through Brevo's HTTPS API when BREVO_API_KEY is set. SMTP remains for other hosts.
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def password_reset_email_configured():
    sender = os.getenv("SMTP_FROM", "").strip()
    return bool(sender and (os.getenv("BREVO_API_KEY", "").strip() or os.getenv("SMTP_HOST", "").strip()))


def _send_with_brevo(api_key, sender, recipient, subject, text):
    payload = {
        "sender": {"email": sender, "name": os.getenv("MAIL_FROM_NAME", "Nirapod AI").strip() or "Nirapod AI"},
        "to": [{"email": recipient}],
        "subject": subject,
        "textContent": text,
    }
    request = Request(
        BREVO_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"api-key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            return 200 <= response.status < 300
    except (URLError, OSError, ValueError):
        return False


def send_password_reset_email(recipient, token):
    """Send a reset token without logging or returning the secret to the client."""
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    brevo_key = os.getenv("BREVO_API_KEY", "").strip()
    if not sender or not (host or brevo_key):
        return False
    port = int(os.getenv("SMTP_PORT", "587"))
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    base_url = os.getenv("NIRAPOD_RESET_BASE_URL", "").strip()
    link = f"{base_url}?{urlencode({'token': token})}" if base_url else ""
    message = EmailMessage()
    message["Subject"] = "Reset your Nirapod AI password"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "A password reset was requested for your Nirapod AI account.\n\n"
        f"Reset token: {token}\n\n"
        + (f"Reset link: {link}\n\n" if link else "")
        + "The token expires in 30 minutes and can be used once. "
        "If you did not request this, you can ignore this email."
    )
    if brevo_key:
        return _send_with_brevo(brevo_key, sender, recipient, message["Subject"], message.get_content())
    context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=context, timeout=10) as client:
                if username:
                    client.login(username, password)
                client.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=10) as client:
                client.starttls(context=context)
                if username:
                    client.login(username, password)
                client.send_message(message)
        return True
    except (OSError, smtplib.SMTPException):
        return False
