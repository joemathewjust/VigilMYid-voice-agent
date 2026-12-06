"""Offline tests: a scripted stand-in for Claude, no network, no Twilio, emails go to a temp outbox."""
import copy
import email
import os
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from voice_agent.compliance import check_outbound, within_calling_hours
from voice_agent.config import Settings
from voice_agent.server import create_app, spoken_number
from voice_agent.tools import TOOLS

SYD = ZoneInfo("Australia/Sydney")


class Block(SimpleNamespace):
    def model_dump(self, exclude_none=False):
        return {k: v for k, v in vars(self).items() if v is not None or not exclude_none}


def text(t):
    return Block(type="text", text=t)


def tool(tool_name, **inp):
    return Block(type="tool_use", id=f"tu_{tool_name}_{len(inp)}", name=tool_name, input=inp)


class FakeClaude:
    """Returns queued responses in order and records each request."""

    def __init__(self, script):
        self.script, self.requests = list(script), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))
        self.messages = SimpleNamespace(create=self._summary)

    def _create(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        content = self.script.pop(0)
        stop = "tool_use" if any(b.type == "tool_use" for b in content) else "end_turn"
        return SimpleNamespace(content=content, stop_reason=stop)

    def _summary(self, **kw):
        return SimpleNamespace(content=[text("Caller booked a consultation and left a complaint.")])


def next_weekday():
    d = datetime.now(SYD).date() + timedelta(days=2)
    while d.weekday() > 4:
        d += timedelta(days=1)
    return d.isoformat()


@pytest.fixture
def make_app(tmp_path):
    def build(script):
        s = Settings()
        s.dry_run, s.db_path, s.outbox_dir = True, str(tmp_path / "t.db"), str(tmp_path / "outbox")
        s.twilio_auth_token, s.admin_token, s.team_email = "", "secret", "team@example.com"
        s.complaints_email = "complaints@example.com"
        fake = FakeClaude(script)
        app = create_app(s, client=fake)
        return app, app.test_client(), fake, s
    return build


def outbox(s):
    if not os.path.isdir(s.outbox_dir):
        return []
    out = []
    for name in sorted(os.listdir(s.outbox_dir)):
        if not name.endswith(".eml"):
            continue
        with open(os.path.join(s.outbox_dir, name), "rb") as fh:
            out.append(email.message_from_bytes(fh.read()))
    return out


def test_inbound_greeting_discloses_ai_and_recording(make_app):
    app, web, _, _ = make_app([])
    xml = web.post("/voice/inbound", data={"CallSid": "CA1", "From": "+61412345678"}).get_data(as_text=True)
    assert "automated assistant" in xml and "recorded" in xml
    assert 'language="en-AU"' in xml and "<Gather" in xml


def test_booking_then_complaint_then_hangup_emails_team(make_app):
    day = next_weekday()
    slot = f"{day}T10:00"
    app, web, fake, s = make_app([
        [tool("check_availability", date=day)],
        [text("I've got 10 am free. Shall I book that?")],
        [tool("book_appointment", name="Sam Lee", phone=None, email=None, kind="consultation",
              starts_at=slot, notes=None)],
        [text("Done, your reference is V M dash...")],
        [tool("record_feedback", kind="complaint", severity="high", name="Sam Lee", email="sam@example.com",
              summary="Removal request not actioned", details="I asked weeks ago and my listing is still up.",
              wants_callback=True)],
        [text("I'm sorry about that. I've passed it to the team and they'll call you back.")],
        [text("Thanks for calling, bye."), tool("end_call", reason="done")],
    ])
    web.post("/voice/inbound", data={"CallSid": "CA2", "From": "0412 345 678"})
    web.post("/voice/gather", data={"CallSid": "CA2", "SpeechResult": "Can I book a consultation Tuesday?"})
    web.post("/voice/gather", data={"CallSid": "CA2", "SpeechResult": "Yes please, Sam Lee"})
    web.post("/voice/gather", data={"CallSid": "CA2", "SpeechResult": "Also I want to complain"})
    xml = web.post("/voice/gather", data={"CallSid": "CA2", "SpeechResult": "That's all"}).get_data(as_text=True)
    assert "<Hangup" in xml

    store = app.config["store"]
    [appt] = store.find_appointments(phone="+61412345678")
    assert appt["starts_at"] == slot and appt["name"] == "Sam Lee"

    [sms] = [n for n in os.listdir(s.outbox_dir) if n.startswith("sms-")]
    with open(os.path.join(s.outbox_dir, sms)) as fh:
        sms_body = fh.read()
    assert "To: +61412345678" in sms_body and appt["ref"] in sms_body and "is booked for" in sms_body

    mails = outbox(s)
    assert len(mails) == 1 and mails[0]["To"] == "complaints@example.com"
    assert "Complaint (high)" in mails[0]["Subject"] and mails[0]["Reply-To"] == "sam@example.com"

    web.post("/voice/status", data={"CallSid": "CA2", "CallStatus": "completed"})
    web.post("/voice/status", data={"CallSid": "CA2", "CallStatus": "completed"})  # duplicate is ignored
    mails = outbox(s)
    assert len(mails) == 2
    body = mails[1].get_payload()
    assert appt["ref"] in body and "Removal request not actioned" in body and "caller: That's all" in body

    # History is append-only and thinking/tool blocks are sent back unchanged.
    last = fake.requests[-1]["messages"]
    assert last[0]["role"] == "user" and last[1]["role"] == "assistant"
    assert fake.requests[-1]["fallbacks"] == "default"


def test_double_booking_is_refused(make_app):
    day = next_weekday()
    slot = f"{day}T11:00"
    book = dict(name="A", phone=None, email=None, kind="consultation", starts_at=slot, notes=None)
    app, web, fake, _ = make_app([
        [tool("book_appointment", **book)], [text("Booked.")],
        [tool("book_appointment", **{**book, "name": "B"})], [text("That time's gone.")],
    ])
    for sid, num in (("CA3", "+61400000001"), ("CA4", "+61400000002")):
        web.post("/voice/inbound", data={"CallSid": sid, "From": num})
        web.post("/voice/gather", data={"CallSid": sid, "SpeechResult": "book 11"})
    result = fake.requests[-1]["messages"][-1]["content"][0]
    assert result["is_error"] and "isn't available" in result["content"]


def test_cancel_needs_matching_name(make_app):
    day = next_weekday()
    app, web, fake, _ = make_app([])
    store = app.config["store"]
    ref = store.add_appointment("Sam Lee", "+61412345678", None, "consultation", f"{day}T09:00", None, "x")
    fake.script += [
        [tool("cancel_appointment", ref=ref, name="Someone Else")], [text("That doesn't match.")],
        [tool("cancel_appointment", ref=ref, name="sam lee")], [text("Cancelled.")],
    ]
    web.post("/voice/inbound", data={"CallSid": "CA5", "From": "+61499999999"})
    web.post("/voice/gather", data={"CallSid": "CA5", "SpeechResult": "cancel"})
    assert store.get_appointment(ref)["status"] == "booked"
    web.post("/voice/gather", data={"CallSid": "CA5", "SpeechResult": "it's Sam Lee"})
    assert store.get_appointment(ref)["status"] == "cancelled"


def test_silence_reprompts_then_hangs_up(make_app):
    app, web, _, _ = make_app([])
    web.post("/voice/inbound", data={"CallSid": "CA6", "From": "+61412345678"})
    for _ in range(2):
        assert "<Gather" in web.post("/voice/gather", data={"CallSid": "CA6"}).get_data(as_text=True)
    assert "<Hangup" in web.post("/voice/gather", data={"CallSid": "CA6"}).get_data(as_text=True)


def test_calling_hours():
    at = lambda *a: datetime(*a, tzinfo=SYD)
    assert within_calling_hours(at(2026, 10, 20, 9, 0))[0]          # Tuesday 9am
    assert not within_calling_hours(at(2026, 10, 20, 20, 0))[0]     # Tuesday 8pm
    assert within_calling_hours(at(2026, 10, 24, 16, 59))[0]        # Saturday before 5pm
    assert not within_calling_hours(at(2026, 10, 24, 17, 0))[0]     # Saturday 5pm
    assert not within_calling_hours(at(2026, 10, 25, 12, 0))[0]     # Sunday
    assert not within_calling_hours(at(2026, 12, 25, 12, 0))[0]     # Christmas


def test_outbound_rules():
    s = Settings()
    tue_10am_syd = datetime(2026, 10, 20, 10, 0, tzinfo=SYD)
    assert check_outbound("0412 345 678", "appointment_reminder", "NSW", s, now=tue_10am_syd) == (True, "")
    assert not check_outbound("0412345678", "marketing", "NSW", s, now=tue_10am_syd)[0]
    # 10am in Sydney is 7am in Perth.
    assert "calling hours" in check_outbound("0412345678", "appointment_reminder", "WA", s, now=tue_10am_syd)[1]
    dncr = {"+61412345678"}
    assert not check_outbound("0412345678", "feedback_followup", "NSW", s, dncr, now=tue_10am_syd)[0]


def test_admin_outbound_dry_run_and_auth(make_app):
    app, web, _, _ = make_app([])
    body = {"to": "0412345678", "purpose": "complaint_callback", "name": "Sam", "state": "NSW"}
    assert web.post("/admin/outbound", json=body).status_code == 401
    r = web.post("/admin/outbound", json={**body, "purpose": "marketing"}, headers={"Authorization": "Bearer secret"})
    assert r.status_code == 422


def test_tools_are_strict_schemas():
    for t in TOOLS:
        schema = t["input_schema"]
        assert t["strict"] and schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_spoken_number():
    assert spoken_number("+61290001234") == "0 2, 9 0 0 0, 1 2 3 4"
    assert spoken_number("+61412345678") == "0 4 1 2, 3 4 5, 6 7 8"


def test_browser_demo_needs_key_and_runs_a_call(make_app):
    day = next_weekday()
    app, web, fake, s = make_app([
        [tool("check_availability", date=day)],
        [text("10 am is free. Shall I book it?")],
        [tool("book_appointment", name="Joe", phone=None, email=None, kind="consultation",
              starts_at=f"{day}T10:00", notes=None)],
        [text("Booked. A text is on its way.")],
    ])
    assert web.get("/demo").status_code == 404          # off without DEMO_KEY
    s.demo_key = "k1"
    assert web.get("/demo?key=wrong").status_code == 404
    assert web.get("/demo?key=k1").status_code == 200
    hdr = {"X-Demo-Key": "k1"}
    r = web.post("/demo/start", json={"phone": "0412 345 678"}, headers=hdr).get_json()
    assert r["sid"].startswith("WEB-") and "automated assistant" in r["say"]
    web.post("/demo/say", json={"sid": r["sid"], "text": "Book me in"}, headers=hdr)
    out = web.post("/demo/say", json={"sid": r["sid"], "text": "Yes, Joe"}, headers=hdr).get_json()
    assert out["say"] == "Booked. A text is on its way."
    assert any(x["kind"] == "text" and x["to"] == "+61412345678" for x in out["sent"])
    end = web.post("/demo/end", json={"sid": r["sid"]}, headers=hdr).get_json()
    assert any(x["kind"] == "email" and x["to"] == "team@example.com" for x in end["sent"])


def test_demo_realistic_voice_is_off_without_elevenlabs_key(make_app):
    app, web, fake, s = make_app([])
    s.demo_key, s.elevenlabs_api_key = "k1", ""
    r = web.post("/demo/start", json={}, headers={"X-Demo-Key": "k1"}).get_json()
    assert r["realistic_voice"] is False
    assert web.post("/demo/tts", json={"text": "hi"}, headers={"X-Demo-Key": "k1"}).status_code == 404
