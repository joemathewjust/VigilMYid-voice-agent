"""Tools Claude can use during a call, and the code that runs them."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .compliance import normalise_au
from .mailer import feedback_email
from .sms import booking_text, send_sms

APPOINTMENT_KINDS = ["consultation", "exposure_review", "report_walkthrough", "removal_followup"]


def _tool(name, description, properties, required):
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


_str = {"type": "string"}
_nullable_str = {"type": ["string", "null"]}

TOOLS = [
    _tool(
        "check_availability",
        "List free appointment start times on one day. Use before offering or booking a time.",
        {"date": {"type": "string", "description": "YYYY-MM-DD in the business timezone"}},
        ["date"],
    ),
    _tool(
        "book_appointment",
        "Book an appointment once the caller has confirmed the time, their name and the appointment type. "
        "Read the booking reference back to them. If text_confirmation is 'sent', tell them a text with the "
        "details is on its way to their mobile.",
        {
            "name": _str,
            "phone": {"type": ["string", "null"], "description": "Null to use the number they're calling from"},
            "email": _nullable_str,
            "kind": {"type": "string", "enum": APPOINTMENT_KINDS},
            "starts_at": {"type": "string", "description": "YYYY-MM-DDTHH:MM, a time check_availability returned"},
            "notes": _nullable_str,
        },
        ["name", "phone", "email", "kind", "starts_at", "notes"],
    ),
    _tool(
        "find_bookings",
        "Find upcoming bookings for the number the caller is calling from, or by booking reference.",
        {"ref": {"type": ["string", "null"], "description": "Booking reference like VM-1A2B3C, if they have it"}},
        ["ref"],
    ),
    _tool(
        "reschedule_appointment",
        "Move a booking to a new free time. The caller must give the booking reference and the name it is under.",
        {"ref": _str, "name": _str, "new_starts_at": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}},
        ["ref", "name", "new_starts_at"],
    ),
    _tool(
        "cancel_appointment",
        "Cancel a booking after the caller confirms. They must give the booking reference and the name it is under.",
        {"ref": _str, "name": _str},
        ["ref", "name"],
    ),
    _tool(
        "record_feedback",
        "Log feedback, a complaint, a compliment or a suggestion. The team is emailed straight away. "
        "Use the caller's own words in details. Severity urgent is for possible identity theft in progress, "
        "safety concerns, or threats of legal action.",
        {
            "kind": {"type": "string", "enum": ["feedback", "complaint", "compliment", "suggestion"]},
            "severity": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
            "name": _nullable_str,
            "email": _nullable_str,
            "summary": {"type": "string", "description": "One sentence for the email subject"},
            "details": _str,
            "wants_callback": {"type": "boolean"},
        },
        ["kind", "severity", "name", "email", "summary", "details", "wants_callback"],
    ),
    _tool(
        "transfer_to_human",
        "Put the caller through to a staff member. Use when they ask for a person, are distressed, "
        "or need something you can't do. Say you're transferring them first.",
        {"reason": _str},
        ["reason"],
    ),
    _tool(
        "end_call",
        "Hang up after saying goodbye, once the caller has nothing else.",
        {"reason": _str},
        ["reason"],
    ),
]


class CallTools:
    """Runs tool calls for one call. `actions` collects what the phone layer should do next."""

    def __init__(self, store, mailer, settings, call_sid, caller, twilio_client=None):
        self.store, self.mailer, self.s = store, mailer, settings
        self.twilio_client = twilio_client
        self.call_sid, self.caller = call_sid, normalise_au(caller or "")
        self.tz = ZoneInfo(settings.timezone)
        self.actions = {}

    def run(self, name, args):
        fn = getattr(self, "t_" + name, None)
        if not fn:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**args)
        except ValueError as exc:
            return {"error": str(exc)}

    # helpers
    def _slots(self, day):
        if day.weekday() not in self.s.open_days:
            return []
        start = datetime(day.year, day.month, day.day, self.s.open_hour, tzinfo=self.tz)
        end = start.replace(hour=self.s.close_hour)
        now = datetime.now(self.tz) + timedelta(hours=1)
        taken = self.store.booked_starts(day.isoformat())
        out, t = [], start
        while t < end:
            key = t.strftime("%Y-%m-%dT%H:%M")
            if t > now and key not in taken:
                out.append(key)
            t += timedelta(minutes=self.s.slot_minutes)
        return out

    def _parse_start(self, value):
        try:
            when = datetime.strptime(value, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("time must look like 2026-10-21T10:30")
        if value not in self._slots(when.date()):
            raise ValueError("that time isn't available; call check_availability and offer a free time")
        return value

    def _owned(self, ref, name):
        appt = self.store.get_appointment(ref)
        if not appt or appt["status"] != "booked":
            raise ValueError("no active booking with that reference")
        # Reference plus the name on the booking is the check; the reference is only ever
        # read out to the person who booked.
        if appt["name"].strip().lower() != name.strip().lower():
            raise ValueError("the reference and name don't match our records; offer to take a message for the team")
        return appt

    def _text(self, action, phone, kind, starts_at, ref):
        body = booking_text(self.s.business_name, action, kind, starts_at, ref, self.s.twilio_number)
        return send_sms(self.s, phone, body, self.twilio_client)

    # tools
    def t_check_availability(self, date):
        day = datetime.strptime(date, "%Y-%m-%d").date()
        slots = self._slots(day)
        return {"date": date, "weekday": day.strftime("%A"), "free": slots[:16],
                "note": "" if slots else "No free times that day; we're open weekdays."}

    def t_book_appointment(self, name, phone, email, kind, starts_at, notes):
        phone = normalise_au(phone) if phone else self.caller
        if not phone:
            raise ValueError("ask the caller for a contact number")
        start = self._parse_start(starts_at)
        ref = self.store.add_appointment(name, phone, email, kind, start, notes, self.call_sid)
        sms = self._text("booked", phone, kind, start, ref)
        return {"booked": True, "ref": ref, "starts_at": start, "kind": kind,
                "text_confirmation": "sent" if not sms.startswith(("skipped", "failed")) else sms}

    def t_find_bookings(self, ref):
        today = datetime.now(self.tz).strftime("%Y-%m-%d")
        if ref:
            found = self.store.find_appointments(ref=ref, today_iso=today)
            # Don't confirm details of someone else's booking to an unknown number.
            found = [a for a in found if normalise_au(a["phone"]) == self.caller] or (
                [{"ref": a["ref"], "exists": True, "detail": "ask for the name on the booking before sharing details"}
                 for a in found])
        else:
            found = self.store.find_appointments(phone=self.caller, today_iso=today) if self.caller else []
        keep = ("ref", "name", "kind", "starts_at", "exists", "detail")
        return {"bookings": [{k: a[k] for k in keep if k in a} for a in found]}

    def t_reschedule_appointment(self, ref, name, new_starts_at):
        appt = self._owned(ref, name)
        start = self._parse_start(new_starts_at)
        self.store.update_appointment(appt["ref"], starts_at=start, call_sid=self.call_sid)
        self._text("rescheduled", appt["phone"], appt["kind"], start, appt["ref"])
        return {"rescheduled": True, "ref": appt["ref"], "from": appt["starts_at"], "to": start}

    def t_cancel_appointment(self, ref, name):
        appt = self._owned(ref, name)
        self.store.update_appointment(appt["ref"], status="cancelled", call_sid=self.call_sid)
        self._text("cancelled", appt["phone"], appt["kind"], appt["starts_at"], appt["ref"])
        return {"cancelled": True, "ref": appt["ref"], "was": appt["starts_at"]}

    def t_record_feedback(self, kind, severity, name, email, summary, details, wants_callback):
        fid = self.store.add_feedback(self.call_sid, kind, severity, name, self.caller, email,
                                      summary, details, wants_callback)
        fb = self.store.get_feedback(fid)
        subject, body = feedback_email(fb, self.s.business_name)
        to = self.s.complaints_to if kind == "complaint" else self.s.team_email
        self.mailer.send(to, subject, body, reply_to=email)
        self.store.mark_feedback_emailed(fid)
        return {"logged": True, "id": fid, "team_notified": True,
                "promise": "Tell them the team has it; don't promise outcomes, refunds or timeframes."}

    def t_transfer_to_human(self, reason):
        if self.s.human_transfer_number:
            self.actions["transfer"] = self.s.human_transfer_number
            return {"transferring": True}
        return {"transferring": False,
                "instead": "No one is available to take transfers. Offer to log a callback request with record_feedback."}

    def t_end_call(self, reason):
        self.actions["hangup"] = reason
        return {"ending": True}
