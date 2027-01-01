import html
import re

from cloudflare import Cloudflare

from logger_utils import create_logger
from credential import CloudflareCredential

logger = create_logger("email_manager")

_TAG_RE = re.compile(r"<[^>]+>")
_RESPONSE_LIST_FIELDS = (
    "delivered",
    "queued",
    "permanent_bounces",
    "suppressed_recipients",
)


class EmailDeliveryError(RuntimeError):
    """Cloudflare did not accept the recipient (bounced, suppressed, etc.)."""


def _html_to_text(body: str) -> str:
    """Crude plain-text alternative for the multipart email (deliverability)."""
    return html.unescape(_TAG_RE.sub("", body)).strip()


def _response_lists(response):
    """Normalize the Cloudflare v5.11 recipient lists, or None for other shapes."""
    if not any(hasattr(response, field) for field in _RESPONSE_LIST_FIELDS):
        return None
    normalized = {}
    for field in _RESPONSE_LIST_FIELDS:
        value = getattr(response, field, None) or []
        if isinstance(value, str):
            value = [value]
        normalized[field] = [str(address).strip().lower() for address in value]
    return normalized


def _recipient_accepted(response, receiver_email):
    lists = _response_lists(response)
    if lists is None:
        return None
    recipient = str(receiver_email or "").strip().lower()
    queued_or_delivered = (
        recipient in lists["delivered"] or recipient in lists["queued"]
    )
    blocked = (
        recipient in lists["permanent_bounces"]
        or recipient in lists["suppressed_recipients"]
    )
    return queued_or_delivered and not blocked


def send_email(body, subject, receiver_email, is_html=True, sender=None, *, raise_on_error=False) -> bool:
    """Send a transactional email via Cloudflare Email Service.

    `sender` is the from-address (e.g. welcome@ vs notification@); defaults to
    the welcome sender. Fail-soft by default (log, return bool); callers that
    need delivery feedback pass `raise_on_error=True`.
    """
    if is_html:
        html_body, text_body = body, _html_to_text(body)
    else:
        html_body, text_body = None, body

    try:
        client = Cloudflare(api_token=CloudflareCredential.get_token())
        response = client.email_sending.send(
            account_id=CloudflareCredential.get_account_id(),
            from_=sender or CloudflareCredential.get_welcome_from(),
            to=receiver_email,
            subject=subject,
            html=html_body,
            text=text_body,
        )
        accepted = _recipient_accepted(response, receiver_email)
        logger.info(
            f"Email send result for {receiver_email}: accepted={accepted} "
            f"delivered={getattr(response, 'delivered', None)} "
            f"queued={getattr(response, 'queued', None)} "
            f"permanent_bounces={getattr(response, 'permanent_bounces', None)} "
            f"suppressed={getattr(response, 'suppressed_recipients', None)}"
        )
        if accepted is False:
            if raise_on_error:
                raise EmailDeliveryError(
                    f"Email to {receiver_email} was not accepted by Cloudflare"
                )
            return False
        return True
    except EmailDeliveryError:
        raise
    except Exception as e:
        logger.error(f"Error while sending email to {receiver_email}: {e}")
        if raise_on_error:
            raise
        return False
