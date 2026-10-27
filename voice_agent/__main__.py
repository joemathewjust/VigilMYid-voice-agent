"""python -m voice_agent serve          run the Twilio webhook server on :8080
python -m voice_agent simulate       talk to the agent by typing, as if you were a caller
python -m voice_agent call --to 0412345678 --purpose appointment_reminder --name Sam --state NSW
                                     request an outbound call (dry run unless VOICE_DRY_RUN=0)
"""
import argparse
import json

from .config import Settings


def simulate(settings, caller):
    from .server import create_app
    app = create_app(settings)
    web = app.test_client()
    sid = "SIM-" + caller[-4:]
    xml = web.post("/voice/inbound", data={"CallSid": sid, "From": caller}).get_data(as_text=True)
    store = app.config["store"]
    print("agent:", store.get_call(sid)["transcript"][-1]["text"])
    while True:
        try:
            heard = input("you:   ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        xml = web.post("/voice/gather", data={"CallSid": sid, "SpeechResult": heard}).get_data(as_text=True)
        print("agent:", store.get_call(sid)["transcript"][-1]["text"])
        if "<Hangup" in xml or "<Dial" in xml:
            print("(call ends" + (", transferring)" if "<Dial" in xml else ")"))
            break
    out = app.config["finish_call"](sid)
    print("team summary email:", out)


def main():
    ap = argparse.ArgumentParser(prog="voice_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sim = sub.add_parser("simulate")
    sim.add_argument("--from", dest="caller", default="+61412345678")
    call = sub.add_parser("call")
    call.add_argument("--to", required=True)
    call.add_argument("--purpose", required=True)
    call.add_argument("--name")
    call.add_argument("--brief")
    call.add_argument("--state", help="recipient's state, for calling hours (NSW, VIC, QLD, ...)")
    args = ap.parse_args()
    settings = Settings()

    if args.cmd == "serve":
        from .server import create_app
        create_app(settings).run(host="0.0.0.0", port=8080)
    elif args.cmd == "simulate":
        simulate(settings, args.caller)
    else:
        from .outbound import place_call
        from .store import Store
        print(json.dumps(place_call(settings, Store(settings.db_path), args.to, args.purpose,
                                    args.name, args.brief, args.state), indent=2))


if __name__ == "__main__":
    main()
