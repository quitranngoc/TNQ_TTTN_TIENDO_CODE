import json
from email.utils import parseaddr
from urllib.request import Request, urlopen

from django.core.mail.backends.base import BaseEmailBackend


class WebhookEmailBackend(BaseEmailBackend):
    """Gửi email qua HTTPS Webhook (Google Apps Script) để tương thích hạ tầng chặn cổng SMTP."""

    def __init__(
        self,
        webhook_url: str = "",
        token: str = "",
        timeout: int = 15,
        fail_silently: bool = False,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.fail_silently = fail_silently
        self.webhook_url = (webhook_url or "").strip()
        self.token = (token or "").strip()
        self.timeout = int(timeout or 15)

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        if not self.webhook_url:
            if not self.fail_silently:
                raise ValueError("EMAIL_WEBHOOK_URL chưa được cấu hình.")
            return 0

        sent_count = 0
        for message in email_messages:
            recipients = list(message.recipients())
            if not recipients:
                continue

            sender_name, _ = parseaddr(message.from_email or "")
            payload = json.dumps(
                {
                    "token": self.token,
                    "to": recipients,
                    "subject": message.subject,
                    "body": message.body,
                    "sender_name": sender_name or "TicketDesk",
                }
            ).encode("utf-8")

            req = Request(
                self.webhook_url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                result = json.loads(raw)
                if not result.get("ok"):
                    raise OSError(f"Webhook email error: {result.get('error', 'unknown')}")
                sent_count += 1
            except Exception:
                if not self.fail_silently:
                    raise

        return sent_count
