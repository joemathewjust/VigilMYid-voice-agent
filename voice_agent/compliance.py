"""Australian rules the agent follows. This is an operational summary, not legal advice;
have it reviewed before going live.

Inbound and outbound recording
  Telecommunications (Interception and Access) Act 1979 and state surveillance device
  laws: tell the other party at the start of the call that it is recorded and
  transcribed, and that they are speaking with an automated assistant.

Outbound calls
  Do Not Call Register Act 2006: telemarketing calls (offering or promoting goods or
  services) must not go to numbers on the Register unless the person consented.
  Telecommunications (Telemarketing and Research Calls) Industry Standard 2017:
  calling hours in the recipient's local time are 9am-8pm Monday to Friday and
  9am-5pm Saturday, never Sundays or national public holidays; the caller must say
  who they are and why they're calling, offer to stop calls, and show caller ID.
  The agent applies those hours and disclosures to every outbound call, including
  service calls (reminders, complaint callbacks) that the Standard doesn't strictly cover.
  Marketing calls are not supported at all; see OUTBOUND_PURPOSES.

Email
  Spam Act 2003 covers commercial emails and SMS, not voice calls. The agent only
  emails the VigilMyID team, which is internal and not commercial.

Privacy Act 1988 (APP 3, 5, 11): collect only what the call needs, tell callers
  why, and keep it secure. The agent never asks for passwords, card numbers, TFNs,
  Medicare or licence numbers over the phone.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

# Outbound calls the agent may make. Anything promotional is deliberately absent.
OUTBOUND_PURPOSES = {
    "appointment_reminder": "a reminder about an upcoming appointment",
    "appointment_change": "a change to an existing appointment",
    "complaint_callback": "a follow-up on a complaint or feedback they gave us",
    "feedback_followup": "a short follow-up on their recent experience with us",
    "callback_request": "returning a call they asked us to return",
}

STATE_TZ = {
    "NSW": "Australia/Sydney", "ACT": "Australia/Sydney", "VIC": "Australia/Melbourne",
    "TAS": "Australia/Hobart", "QLD": "Australia/Brisbane", "SA": "Australia/Adelaide",
    "NT": "Australia/Darwin", "WA": "Australia/Perth",
}

# National public holidays, actual and substitute days (Anzac Day 2027 substitute is
# observed in some states only). State holidays are added with extra_holidays.
NATIONAL_HOLIDAYS = {
    date(2026, 1, 1), date(2026, 1, 26), date(2026, 4, 3), date(2026, 4, 6), date(2026, 4, 25),
    date(2026, 12, 25), date(2026, 12, 26), date(2026, 12, 28),
    date(2027, 1, 1), date(2027, 1, 26), date(2027, 3, 26), date(2027, 3, 29), date(2027, 4, 25), date(2027, 4, 26),
    date(2027, 12, 25), date(2027, 12, 26), date(2027, 12, 27), date(2027, 12, 28),
}

RECORDING_NOTICE = (
    "Just so you know, I'm {business}'s automated assistant, and this call is recorded "
    "and transcribed so our team can follow up. You can ask for a person at any time."
)


def recipient_tz(state, fallback_tz):
    return ZoneInfo(STATE_TZ.get((state or "").upper(), fallback_tz))


def within_calling_hours(when, extra_holidays=()):
    """`when` must be timezone-aware, in the recipient's local time."""
    d = when.date()
    if d in NATIONAL_HOLIDAYS or d in set(extra_holidays):
        return False, "public holiday"
    wd, hour = when.weekday(), when.hour + when.minute / 60
    if wd == 6:
        return False, "Sunday"
    end = 17 if wd == 5 else 20
    if not 9 <= hour < end:
        return False, f"outside calling hours (9am to {end - 12}pm recipient time)"
    return True, ""


def load_dncr(path):
    """Numbers from a Do Not Call Register wash, one per line or first CSV column."""
    if not path:
        return set()
    with open(path, encoding="utf-8") as fh:
        return {normalise_au(line.split(",")[0]) for line in fh if line.strip()}


def normalise_au(number):
    digits = "".join(ch for ch in number if ch.isdigit() or ch == "+")
    if digits.startswith("0"):
        digits = "+61" + digits[1:]
    elif digits.startswith("61"):
        digits = "+" + digits
    return digits


def check_outbound(to_number, purpose, state, settings, dncr=frozenset(), now=None, extra_holidays=()):
    """Returns (allowed, reason). Every outbound call goes through this first."""
    if purpose not in OUTBOUND_PURPOSES:
        return False, f"purpose '{purpose}' is not an allowed outbound purpose (no marketing calls)"
    number = normalise_au(to_number)
    if not number.startswith("+61") or len(number) != 12:
        return False, "not a valid Australian number"
    local = (now or datetime.now(ZoneInfo("UTC"))).astimezone(recipient_tz(state, settings.timezone))
    ok, why = within_calling_hours(local, extra_holidays)
    if not ok:
        return False, why
    # Service calls to an existing customer aren't telemarketing, but a number on the
    # Register signals the person doesn't want unsolicited calls, so a person decides.
    if number in dncr and purpose == "feedback_followup":
        return False, "number is on the Do Not Call Register; a staff member should decide"
    return True, ""
