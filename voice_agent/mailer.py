"""Emails to the team. In dry-run mode each email is written to the outbox folder instead."""
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage


class Mailer:
    def __init__(self, settings):
        self.s = settings

    def send(self, to, subject, body, reply_to=None):
        msg = EmailMessage()
        msg["From"] = self.s.email_from
        msg["To"] = to
        msg["Subject"] = subject
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body)
        if (self.s.dry_run and not self.s.email_live) or not self.s.smtp_password:
            os.makedirs(self.s.outbox_dir, exist_ok=True)
            name = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".eml"
            path = os.path.join(self.s.outbox_dir, name)
            with open(path, "wb") as fh:
                fh.write(bytes(msg))
            return path
        with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(self.s.smtp_user, self.s.smtp_password)
            smtp.send_message(msg)
        return "sent"


ARTICLE = {"feedback": "feedback", "complaint": "a complaint", "compliment": "a compliment", "suggestion": "a suggestion"}


def feedback_email(fb, business):
    label = fb["kind"].capitalize()
    subject = f"[{business} phone] {label} ({fb['severity']}): {fb['summary'][:70]}"
    lines = [
        f"A caller left {ARTICLE.get(fb['kind'], fb['kind'])} with the phone assistant.",
        "",
        f"Severity: {fb['severity']}",
        f"Wants a call back: {'yes' if fb['wants_callback'] else 'no'}",
        f"Name: {fb['name'] or 'not given'}",
        f"Phone: {fb['phone'] or 'unknown'}",
        f"Email: {fb['email'] or 'not given'}",
        f"Received: {fb['created_at']} (UTC)",
        "",
        "Summary:",
        fb["summary"],
        "",
        "Details in the caller's words:",
        fb["details"] or "(none)",
        "",
        f"Call reference: {fb['call_sid']}",
        "The full transcript follows in the call summary email when the call ends.",
    ]
    return subject, "\n".join(lines)


def call_summary_email(call, summary, feedback, appointments, business):
    who = call["caller"] or "unknown number"
    subject = f"[{business} phone] {call['direction'].capitalize()} call with {who}"
    lines = [summary.strip(), ""]
    if appointments:
        lines.append("Bookings made or changed on this call:")
        for a in appointments:
            lines.append(f"  {a['ref']}  {a['starts_at']}  {a['kind']}  {a['name']}  ({a['status']})")
        lines.append("")
    if feedback:
        lines.append("Feedback and complaints logged (emailed separately):")
        for f in feedback:
            lines.append(f"  #{f['id']} {f['kind']} ({f['severity']}): {f['summary']}")
        lines.append("")
    lines.append("Transcript:")
    for t in call["transcript"]:
        lines.append(f"  {t['who']}: {t['text']}")
    lines += ["", f"Call reference: {call['call_sid']}", f"Started {call['started_at']}, ended {call['ended_at']} (UTC)"]
    return subject, "\n".join(lines)
