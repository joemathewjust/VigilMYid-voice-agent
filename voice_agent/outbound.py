"""Placing outbound calls. Every request passes the compliance check; in dry-run mode
nothing is dialled and the request is only recorded."""
import secrets

from .compliance import check_outbound, load_dncr, normalise_au


def place_call(settings, store, to_number, purpose, name=None, brief=None, state=None, twilio_client=None, now=None):
    number = normalise_au(to_number)
    ok, reason = check_outbound(number, purpose, state, settings, load_dncr(settings.dncr_file), now=now)
    if not ok:
        rid = store.add_outbound(number, name, purpose, brief, state, "blocked", reason, None)
        return {"id": rid, "status": "blocked", "reason": reason}

    context = {"name": name, "brief": brief}
    if settings.dry_run:
        call_sid = "DRYRUN-" + secrets.token_hex(8)
        store.start_call(call_sid, "outbound", number, purpose, context)
        rid = store.add_outbound(number, name, purpose, brief, state, "dry_run", "dry run: not dialled", call_sid)
        return {"id": rid, "status": "dry_run", "call_sid": call_sid}

    if twilio_client is None:
        from twilio.rest import Client
        twilio_client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
    base = settings.public_base_url.rstrip("/")
    call = twilio_client.calls.create(
        to=number,
        from_=settings.twilio_number,       # caller ID is always shown, as the Standard requires
        url=f"{base}/voice/outbound/answer",
        status_callback=f"{base}/voice/status",
        status_callback_event=["completed"],
        machine_detection="Enable",         # don't talk at voicemail; see the answer handler
    )
    store.start_call(call.sid, "outbound", number, purpose, context)
    rid = store.add_outbound(number, name, purpose, brief, state, "placed", "", call.sid)
    return {"id": rid, "status": "placed", "call_sid": call.sid}
