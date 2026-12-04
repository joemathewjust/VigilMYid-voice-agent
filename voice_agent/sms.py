"""Text-message confirmations to the caller for bookings. Factual service messages only
(no marketing), so the Spam Act's commercial-message rules don't apply. In dry-run mode the
text is written to the outbox folder instead of being sent."""
import os
from datetime import datetime

from .compliance import normalise_au


def is_au_mobile(number):
    return normalise_au(number or "").startswith("+614")


def when_text(starts_at):
    t = datetime.strptime(starts_at, "%Y-%m-%dT%H:%M")
    return t.strftime("%a %d %b at %I:%M %p").replace(" 0", " ")


def booking_text(business, action, appt_kind, starts_at, ref, phone_back):
    what = (appt_kind or "appointment").replace("_", " ")
    if action == "cancelled":
        line = f"Your {what} on {when_text(starts_at)} is cancelled."
    elif action == "rescheduled":
        line = f"Your {what} has moved to {when_text(starts_at)}."
    else:
        line = f"Your {what} is booked for {when_text(starts_at)}."
    back = f" To change it, call {phone_back}." if phone_back and action != "cancelled" else ""
    return f"{business}: {line} Ref {ref}.{back}"


def send_sms(settings, to, body, twilio_client=None):
    to = normalise_au(to or "")
    if not is_au_mobile(to):
        return "skipped: not an Australian mobile number"
    try:
        if settings.dry_run or not settings.twilio_auth_token:
            os.makedirs(settings.outbox_dir, exist_ok=True)
            path = os.path.join(settings.outbox_dir, "sms-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".txt")
            with open(path, "w") as fh:
                fh.write(f"To: {to}\nFrom: {settings.twilio_number}\n\n{body}\n")
            return path
        if twilio_client is None:
            from twilio.rest import Client
            twilio_client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
        twilio_client.messages.create(to=to, from_=settings.twilio_number, body=body)
        return "sent"
    except Exception as exc:  # a failed text must never break the booking itself
        return f"failed: {exc}"
