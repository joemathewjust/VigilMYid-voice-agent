"""Browser voice demo: talk to the receptionist through a web page instead of a phone line.
The browser does speech-to-text and text-to-speech; this module runs the same Brain and tools
as a phone call. Enabled only when DEMO_KEY is set, and every request must carry that key."""
import hmac
import json
import urllib.error
import urllib.request
import os
import secrets
import time

from flask import Blueprint, Response, abort, current_app, jsonify, request, send_from_directory

from .brain import greeting
from .compliance import normalise_au

bp = Blueprint("demo", __name__)
STATIC = os.path.join(os.path.dirname(__file__), "static")


def _check_key():
    s = current_app.config["settings"]
    given = request.headers.get("X-Demo-Key") or request.args.get("key") or ""
    if not s.demo_key or not hmac.compare_digest(given, s.demo_key):
        abort(404)


def _outbox_since(sid):
    """Texts and emails this demo call produced (written to the outbox in dry run)."""
    s = current_app.config["settings"]
    started = current_app.config["demo_started"].get(sid, time.time())
    out = []
    if not os.path.isdir(s.outbox_dir):
        return out
    for name in sorted(os.listdir(s.outbox_dir)):
        path = os.path.join(s.outbox_dir, name)
        if os.path.getmtime(path) + 1 < started:
            continue
        with open(path, "rb") as fh:
            raw = fh.read().decode("utf-8", "replace")
        kind = "text" if name.startswith("sms-") else "email"
        if kind == "email":
            head, _, body = raw.partition("\n\n")
            to = next((l[4:] for l in head.splitlines() if l.startswith("To: ")), "")
            subj = next((l[9:] for l in head.splitlines() if l.startswith("Subject: ")), "")
            out.append({"kind": kind, "to": to, "subject": subj, "body": body.strip()})
        else:
            head, _, body = raw.partition("\n\n")
            out.append({"kind": kind, "to": head.splitlines()[0][4:], "body": body.strip()})
    return out


@bp.get("/demo")
def page():
    _check_key()
    return send_from_directory(STATIC, "demo.html")


@bp.post("/demo/start")
def start():
    _check_key()
    store, brain, s = (current_app.config[k] for k in ("store", "brain", "settings"))
    phone = normalise_au((request.get_json(silent=True) or {}).get("phone") or "")
    sid = "WEB-" + secrets.token_hex(6)
    current_app.config["demo_started"][sid] = time.time()
    store.start_call(sid, "inbound", phone)
    line = greeting(s)
    store.save_conversation(sid, brain.opening_messages(store.get_call(sid), line), [{"who": "assistant", "text": line}])
    return jsonify(sid=sid, say=line, dry_run=s.dry_run, realistic_voice=bool(s.elevenlabs_api_key), email_live=s.email_live and bool(s.smtp_password))


@bp.post("/demo/say")
def say():
    _check_key()
    body = request.get_json(force=True)
    sid, heard = body.get("sid", ""), (body.get("text") or "").strip()
    store, brain = current_app.config["store"], current_app.config["brain"]
    if not sid.startswith("WEB-") or not store.get_call(sid):
        abort(404)
    if not heard:
        return jsonify(say="Sorry, I didn't catch that.", ended=False, sent=_outbox_since(sid))
    text, actions = brain.respond(sid, heard)
    ended = "hangup" in actions or "transfer" in actions
    if "transfer" in actions:
        text += " (On a real call you'd now be put through to a person.)"
    return jsonify(say=text, ended=ended, sent=_outbox_since(sid))


@bp.post("/demo/end")
def end():
    _check_key()
    sid = (request.get_json(force=True) or {}).get("sid", "")
    if not sid.startswith("WEB-"):
        abort(404)
    result = current_app.config["finish_call"](sid)
    return jsonify(summary=result, sent=_outbox_since(sid))


@bp.post("/demo/tts")
def tts():
    """Speaks a reply with ElevenLabs and returns MP3. The key stays on the server."""
    _check_key()
    s = current_app.config["settings"]
    if not s.elevenlabs_api_key:
        abort(404)
    text = ((request.get_json(silent=True) or {}).get("text") or "")[:1500]
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{s.elevenlabs_voice_id}?output_format=mp3_44100_128",
        data=json.dumps({"text": text, "model_id": s.elevenlabs_model,
                         "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.15}}).encode(),
        headers={"xi-api-key": s.elevenlabs_api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return Response(r.read(), mimetype="audio/mpeg")
    except urllib.error.HTTPError as e:
        detail = e.read()[:600].decode("utf-8", "replace")
        try:
            d = json.loads(detail).get("detail")
            detail = d.get("message") or d.get("status") if isinstance(d, dict) else (d or detail)
        except ValueError:
            pass
        print(f"[elevenlabs error] {e.code}: {detail}", flush=True)
        return jsonify(error=f"ElevenLabs said {e.code}: {detail}"), 502
    except urllib.error.URLError as e:
        print(f"[elevenlabs error] {e}", flush=True)
        return jsonify(error=f"Couldn't reach ElevenLabs: {e.reason}"), 502
