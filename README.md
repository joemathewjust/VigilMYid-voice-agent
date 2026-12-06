# VigilMyID phone voice agent

Answers the company phone, talks with callers using Claude, and:

- **takes feedback and complaints** and emails each one to the team straight away
  (complaints go to `COMPLAINTS_EMAIL`, everything else to `TEAM_EMAIL`)
- **books, finds, reschedules and cancels appointments** in its own calendar, and texts the
  caller's mobile a confirmation with the time and booking reference (`voice_agent/sms.py`)
- **makes outbound calls** for reminders, booking changes and complaint call-backs
- **emails a summary of every call** (what happened, bookings, feedback, full transcript)
- **puts callers through to a person** when they ask, or takes a message if no one is set up

It starts in **dry-run mode**: no calls are dialled and emails are saved as `.eml` files in
`outbox/`. Nothing real happens until you set the accounts up and turn dry run off.

## How a call flows

```
caller ─▶ Twilio AU number ─▶ POST /voice/inbound   greeting + AI and recording notice
          speech-to-text   ─▶ POST /voice/gather    Claude replies, may use tools:
                                                    check_availability, book_appointment,
                                                    find_bookings, reschedule_appointment,
                                                    cancel_appointment, record_feedback,
                                                    transfer_to_human, end_call
          call ends        ─▶ POST /voice/status    summary email to the team
staff  ─▶ POST /admin/outbound ─▶ compliance check ─▶ Twilio dials ─▶ /voice/outbound/answer
```

Twilio does the speech recognition (`en-AU`) and the voice (Amazon Polly Olivia, Australian).
Claude (`claude-opus-5-5` at low effort, for quick replies) decides what to say and which tool
to use. Bookings, feedback and call records live in a SQLite file.

## Try it now, without any accounts

```
pip install -r requirements.txt
python3 -m pytest -q                       # 10 offline tests with a scripted stand-in for Claude
export ANTHROPIC_API_KEY=sk-ant-...        # only this is needed for the next line
python3 -m voice_agent simulate            # type as if you were the caller
python3 -m voice_agent call --to 0412345678 --purpose appointment_reminder --name Sam --state NSW
```

`simulate` runs the real webhooks and real Claude; only the phone line is replaced by your
keyboard. Emails it would send land in `outbox/`.

## Typed demo on a Mac

`bash run-demo.command` sets up a virtualenv, checks your Claude API key, and lets you chat as a
caller. Test mode is forced on; texts and emails land in `outbox/`.

## Talk to it in a browser

`bash run-voice-demo.command` starts the server on your Mac and opens `/demo`: a page with a mic
button that uses the browser's speech recognition and voice, and the same Claude brain and tools as a
phone call. Texts and emails it would send show on the page. On a server, set `DEMO_KEY` and open
`https://<server>/demo?key=<DEMO_KEY>`; set `EMAIL_LIVE=1` (with SMTP settings) to send real emails
while calls and texts stay in test mode.

## Going live

1. **Twilio**: create an account, complete the Australian regulatory bundle (proof of
   business address is required for AU numbers), buy a local or 1300 number. Set its Voice
   webhook to `POST https://<your server>/voice/inbound` and status callback to
   `POST https://<your server>/voice/status`.
2. **Claude**: get an API key from console.anthropic.com.
3. **Email**: an SMTP mailbox (Google Workspace, Microsoft 365, SendGrid, etc.) for `EMAIL_FROM`.
4. Copy `.env.example` to `.env`, fill it in, keep `VOICE_DRY_RUN=1`, run
   `python3 -m voice_agent serve` behind HTTPS (any small cloud server; Sydney region keeps
   latency down), and ring the number.
5. When calls and emails look right, set `VOICE_DRY_RUN=0`. The server refuses Twilio
   webhooks without `TWILIO_AUTH_TOKEN` once dry run is off, and checks every request's
   Twilio signature.

## Hosting without a terminal (Render)

The repo includes a `Dockerfile` and `render.yaml`, so it can run on Render with clicks only:

1. Put this folder in a GitHub repository (Claude can do this once GitHub is connected).
2. On render.com: New, Blueprint, pick the repository. Render reads `render.yaml`.
3. Fill in the keys it asks for. `PUBLIC_BASE_URL` is the `https://...onrender.com` address Render shows.
4. In Twilio, point the number's Voice webhook at that address plus `/voice/inbound`, and the
   status callback at `/voice/status`.
5. Ring the number. `GET /health` shows whether it's up and still in dry run.

The Starter plan (about US$7 a month) is needed because free servers sleep and would miss calls.
Render's closest region is Singapore; for lower delay, the same Docker image runs on Fly.io in Sydney.

Outbound calls are requested by staff (or another system) with:

```
curl -X POST https://<server>/admin/outbound -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"to":"0412345678","purpose":"complaint_callback","name":"Sam","state":"VIC","brief":"Re removal request #41"}'
```

`GET /admin/bookings` lists upcoming appointments.

## Australian rules built in

Summary for operations, not legal advice; please have it checked before launch.

| Rule | What the agent does |
| --- | --- |
| Call recording (Telecommunications (Interception and Access) Act 1979, state surveillance laws) | Says at the start of every call that it's an automated assistant and the call is recorded and transcribed. |
| Telemarketing and Research Calls Industry Standard 2017 | Outbound calls only 9am–8pm weekdays and 9am–5pm Saturday in the recipient's state, never Sundays or national public holidays. Says who's calling and why, shows caller ID, stops if asked not to be called again. |
| Do Not Call Register Act 2006 | No marketing calls at all: only reminder, booking change, complaint call-back, feedback follow-up and call-back purposes are allowed. Numbers on a DNCR wash file (`DNCR_FILE`) are refused for feedback follow-ups. |
| Spam Act 2003 | Applies to email and SMS, not calls. The agent only emails your own team. |
| Privacy Act 1988 | Never asks for passwords, card, TFN, Medicare, passport or licence numbers. Booking details are only shared after the caller gives the reference and the name on it. |

Add state public holidays with `extra_holidays` in `compliance.within_calling_hours`; the
built-in list covers national holidays for 2026 and 2027.

## Files

| File | What it does |
| --- | --- |
| `voice_agent/server.py` | Twilio webhooks, silence handling, transfers, admin endpoints |
| `voice_agent/brain.py` | Claude prompt and the per-utterance tool loop, call summaries |
| `voice_agent/tools.py` | Booking, feedback, transfer and hang-up tools |
| `voice_agent/compliance.py` | Calling hours, allowed purposes, DNCR check, recording notice |
| `voice_agent/outbound.py` | Places outbound calls (or records them in dry run) |
| `voice_agent/mailer.py` | Feedback and call-summary emails |
| `voice_agent/store.py` | SQLite tables for calls, appointments, feedback, outbound requests |

## Not yet done

- Real accounts: Twilio number, Claude key and SMTP mailbox are placeholders.
- Live test against the Claude API: the tests use a scripted stand-in, since no key was available.
- Syncing bookings to Google or Outlook calendar, and SMS confirmations to callers.
- Turn-by-turn latency is roughly speech recognition plus one Claude reply; if it feels slow,
  switching to Twilio ConversationRelay (streaming) is the next step.
