"""Twilio webhooks. Point the Australian number's Voice webhook at POST /voice/inbound and
its status callback at POST /voice/status."""
import functools

from flask import Flask, Response, abort, jsonify, request
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Gather, VoiceResponse

from .brain import Brain, greeting
from .compliance import OUTBOUND_PURPOSES
from .config import Settings
from .mailer import Mailer, call_summary_email
from .outbound import place_call
from .store import Store

MAX_SILENCES = 2


def spoken_number(e164):
    """+61290001234 -> '0 2, 9 0 0 0, 1 2 3 4' so the voice reads it digit by digit."""
    local = "0" + e164[3:] if e164.startswith("+61") else e164
    groups = [local[:2], local[2:6], local[6:]] if local[1] in "2378" else [local[:4], local[4:7], local[7:]]
    return ", ".join(" ".join(g) for g in groups if g)


def create_app(settings=None, client=None, twilio_client=None):
    s = settings or Settings()
    store, mailer = Store(s.db_path), Mailer(s)
    brain = Brain(s, store, mailer, client=client)
    app = Flask(__name__)
    app.config.update(store=store, brain=brain, settings=s)
    validator = RequestValidator(s.twilio_auth_token) if s.twilio_auth_token else None

    def twilio_only(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            if validator:
                url = s.public_base_url.rstrip("/") + request.full_path.rstrip("?")
                if not validator.validate(url, request.form, request.headers.get("X-Twilio-Signature", "")):
                    abort(403)
            elif not s.dry_run:
                abort(503, "TWILIO_AUTH_TOKEN must be set when VOICE_DRY_RUN is off")
            return fn(*a, **kw)
        return wrapper

    def admin_only(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            if not s.admin_token or request.headers.get("Authorization") != f"Bearer {s.admin_token}":
                abort(401)
            return fn(*a, **kw)
        return wrapper

    def twiml(vr):
        return Response(str(vr), mimetype="text/xml")

    def say(vr, text):
        vr.say(text, voice=s.tts_voice, language="en-AU")

    def listen(vr, text):
        g = Gather(input="speech", action="/voice/gather", method="POST", language="en-AU",
                   speech_timeout="auto", speech_model="phone_call", enhanced=True)
        g.say(text, voice=s.tts_voice, language="en-AU")
        vr.append(g)
        # Reached only when the caller says nothing.
        vr.redirect("/voice/gather?silence=1", method="POST")
        return vr

    def begin(call_sid, line):
        call = store.get_call(call_sid)
        msgs = brain.opening_messages(call, line)
        store.save_conversation(call_sid, msgs, [{"who": "assistant", "text": line}])

    @app.get("/health")
    def health():
        return {"ok": True, "dry_run": s.dry_run}

    @app.post("/voice/inbound")
    @twilio_only
    def inbound():
        sid = request.form["CallSid"]
        store.start_call(sid, "inbound", request.form.get("From", ""))
        line = greeting(s)
        begin(sid, line)
        return twiml(listen(VoiceResponse(), line))

    @app.post("/voice/outbound/answer")
    @twilio_only
    def outbound_answer():
        sid = request.form["CallSid"]
        call = store.get_call(sid) or abort(404)
        vr = VoiceResponse()
        if request.form.get("AnsweredBy", "human").startswith("machine"):
            # Voicemail: no personal details, just who called and how to call back.
            say(vr, f"Hi, this is {s.business_name}. Please call us back on {spoken_number(s.twilio_number)}. Thanks.")
            vr.hangup()
            return twiml(vr)
        name = call["context"].get("name")
        line = (f"Hi{', is this ' + name if name else ''}? This is {s.business_name}'s automated assistant, "
                f"calling about {OUTBOUND_PURPOSES[call['purpose']]}. This call is recorded and transcribed "
                f"so our team can follow up. Is now a good time?")
        begin(sid, line)
        return twiml(listen(vr, line))

    @app.post("/voice/gather")
    @twilio_only
    def gather():
        sid = request.form["CallSid"]
        call = store.get_call(sid) or abort(404)
        heard = (request.form.get("SpeechResult") or "").strip()
        vr = VoiceResponse()
        if not heard:
            silences = call["context"].get("silences", 0) + 1
            call["context"]["silences"] = silences
            store.set_context(sid, call["context"])
            if silences > MAX_SILENCES:
                say(vr, "I can't hear anything, so I'll hang up now. Please call back any time. Bye.")
                vr.hangup()
                return twiml(vr)
            return twiml(listen(vr, "Sorry, I didn't catch that. Are you still there?"))

        text, actions = brain.respond(sid, heard)
        if "transfer" in actions:
            say(vr, text)
            vr.dial(actions["transfer"], caller_id=s.twilio_number)
        elif "hangup" in actions:
            say(vr, text)
            vr.hangup()
        else:
            listen(vr, text)
        return twiml(vr)

    @app.post("/voice/status")
    @twilio_only
    def status():
        sid = request.form.get("CallSid", "")
        if request.form.get("CallStatus") in ("completed", "busy", "failed", "no-answer", "canceled"):
            finish_call(sid)
        return ("", 204)

    def finish_call(sid):
        store.end_call(sid)
        call = store.get_call(sid)
        if not call or not store.mark_summary_sent(sid):
            return None
        summary = brain.summarise(call)
        subject, body = call_summary_email(call, summary, store.feedback_for_call(sid),
                                           store.appointments_for_call(sid), s.business_name)
        return mailer.send(s.team_email, subject, body)

    app.config["finish_call"] = finish_call
    app.config["demo_started"] = {}
    from .demo import bp as demo_bp
    app.register_blueprint(demo_bp)

    @app.post("/admin/outbound")
    @admin_only
    def admin_outbound():
        body = request.get_json(force=True)
        result = place_call(s, store, body["to"], body["purpose"], name=body.get("name"),
                            brief=body.get("brief"), state=body.get("state"), twilio_client=twilio_client)
        return jsonify(result), (200 if result["status"] != "blocked" else 422)

    @app.get("/admin/bookings")
    @admin_only
    def admin_bookings():
        return jsonify(store.find_appointments(include_past=request.args.get("past") == "1"))

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=8080)
