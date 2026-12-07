"""The conversation: one Claude request loop per caller utterance."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import sys
import anthropic

from .compliance import OUTBOUND_PURPOSES, RECORDING_NOTICE
from .knowledge import FACTS
from .tools import TOOLS, CallTools

SYSTEM = """You are the phone assistant for {business}, an Australian service that helps people find \
and reduce where their personal details are exposed online (data breaches, data broker listings, \
old profiles), and helps them remove it.

You are speaking on a phone call. Everything you write is read aloud by a text-to-speech voice, so:
- Reply in one to three short sentences of plain spoken Australian English. No lists, markdown, \
emoji, URLs or abbreviations that don't read aloud well.
- Say times like "Tuesday the 21st at 10:30 am". Read booking references slowly, character by character.
- Ask one question at a time. If speech recognition gave you something garbled, ask them to repeat it.

What you can do:
- Take feedback, complaints, compliments and suggestions with record_feedback. For a complaint, \
listen, acknowledge how they feel, get the facts in their words, ask if they'd like a call back, \
log it, and tell them the team has it. Never promise refunds, outcomes or timeframes, and never \
argue or blame the caller.
- Book, find, reschedule and cancel appointments. Always check_availability before offering times, \
confirm the time and their name before booking, and read the booking reference back. To change \
or cancel a booking they must give the reference and the name on it.
- Answer questions about {business} using the facts below. If you don't know something, say so and \
offer to take a message. Mention the free scan on the website when it would help.
- Transfer to a person when asked, when the caller is distressed, or when you're out of your depth.

Rules:
- Never ask for or repeat passwords, card or bank numbers, tax file numbers, Medicare, passport or \
licence numbers. If a caller starts reading one out, stop them politely.
- Don't give legal or financial advice. If someone says their identity is being misused right now, \
log it as an urgent complaint and suggest they also contact IDCARE on 1800 595 160, and their bank \
if money is involved.
- Only discuss a booking's details with the caller once they've identified themselves as above.
- When the caller is done, say goodbye and use end_call.
"""

OUTBOUND_ADDENDUM = """
This is an outbound call you are making to {name}. Purpose: {purpose_text}.
Notes from the team: {brief}
Open by saying who you are, that you're {business}'s automated assistant calling about \
{purpose_text}, and that the call is recorded. Ask if now is a good time. If they say no, ask when \
suits, log it with record_feedback as a callback request, and end the call. If they ask not to be \
called again, confirm you'll pass that on, log it as feedback with severity high, and end the call. \
Don't sell or promote anything.
"""


def greeting(settings):
    notice = RECORDING_NOTICE.format(business=settings.business_name)
    return f"Hi, thanks for calling {settings.business_name}. {notice} How can I help today?"


class Brain:
    def __init__(self, settings, store, mailer, client=None):
        self.s, self.store, self.mailer = settings, store, mailer
        self.client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key or None)

    def _system(self, call):
        text = SYSTEM.format(business=self.s.business_name) + FACTS
        if call["direction"] == "outbound":
            ctx = call["context"]
            text += OUTBOUND_ADDENDUM.format(
                name=ctx.get("name") or "the customer", business=self.s.business_name,
                purpose_text=OUTBOUND_PURPOSES[call["purpose"]], brief=ctx.get("brief") or "none",
            )
        return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]

    def _create(self, system, messages):
        return self.client.beta.messages.create(
            model=self.s.model,
            max_tokens=2048,
            system=system,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": self.s.effort},
            # On a safety decline the API retries on a suitable fallback model in the same call.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def opening_messages(self, call, first_line):
        now = datetime.now(ZoneInfo(self.s.timezone)).strftime("%A %d %B %Y, %I:%M %p")
        return [
            {"role": "user", "content": f"[Call connected. Number: {call['caller'] or 'withheld'}. "
                                        f"Local time: {now} ({self.s.timezone}).]"},
            {"role": "assistant", "content": first_line},
        ]

    def respond(self, call_sid, heard):
        """Takes what the caller said, returns (what to say, actions for the phone layer)."""
        call = self.store.get_call(call_sid)
        messages, transcript = call["messages"], call["transcript"]
        messages.append({"role": "user", "content": heard})
        transcript.append({"who": "caller", "text": heard})
        tools = CallTools(self.store, self.mailer, self.s, call_sid, call["caller"])
        system = self._system(call)
        spoken = []

        for _ in range(6):
            try:
                resp = self._create(system, messages)
            except anthropic.APIError as e:
                print(f"[claude api error] {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                spoken = ["Sorry, I'm having trouble on my end. Let me take a message so the team can call you back."]
                tools.actions.setdefault("fallback", "api_error")
                break
            # Keep the full content, thinking blocks included, so history stays append-only.
            messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]})
            spoken += [b.text for b in resp.content if b.type == "text" and b.text.strip()]
            if resp.stop_reason == "refusal":
                spoken = ["Sorry, I can't help with that one. I can pass a message to the team if you like."]
                break
            if resp.stop_reason != "tool_use":
                break
            results = []
            for block in resp.content:
                if block.type == "tool_use":
                    out = tools.run(block.name, block.input)
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out),
                                    **({"is_error": True} if "error" in out else {})})
            messages.append({"role": "user", "content": results})
            # Once the call is ending, stop unless Claude still has to say goodbye.
            if {"hangup", "transfer"} & tools.actions.keys() and spoken:
                break

        say = " ".join(spoken) or "Sorry, could you say that again?"
        transcript.append({"who": "assistant", "text": say})
        self.store.save_conversation(call_sid, messages, transcript)
        return say, tools.actions

    def summarise(self, call):
        lines = "\n".join(f"{t['who']}: {t['text']}" for t in call["transcript"])
        if not lines:
            return "The caller hung up before saying anything."
        try:
            resp = self.client.messages.create(
                model=self.s.model, max_tokens=1024, output_config={"effort": "low"},
                messages=[{"role": "user", "content":
                           "Summarise this phone call for the team in 3 to 5 plain sentences: who called, what "
                           "they wanted, what was done, and anything the team must follow up.\n\n" + lines}],
            )
            return "".join(b.text for b in resp.content if b.type == "text") or "(no summary)"
        except anthropic.APIError:
            return "(Automatic summary unavailable; see transcript.)"
