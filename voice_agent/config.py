"""Settings, read from environment variables. Every secret is a placeholder until set."""
import os
from dataclasses import dataclass, field


def _env(name, default=""):
    return os.environ.get(name, default)


def _flag(name, default):
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes")


@dataclass
class Settings:
    # Safety: while true, no real calls are placed and no real emails are sent.
    dry_run: bool = field(default_factory=lambda: _flag("VOICE_DRY_RUN", True))

    business_name: str = field(default_factory=lambda: _env("BUSINESS_NAME", "VigilMyID"))
    timezone: str = field(default_factory=lambda: _env("BUSINESS_TZ", "Australia/Sydney"))
    # Opening hours for appointments, local time, Mon=0 .. Sun=6.
    open_days: tuple = (0, 1, 2, 3, 4)
    open_hour: int = field(default_factory=lambda: int(_env("OPEN_HOUR", "9")))
    close_hour: int = field(default_factory=lambda: int(_env("CLOSE_HOUR", "17")))
    slot_minutes: int = field(default_factory=lambda: int(_env("SLOT_MINUTES", "30")))

    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    model: str = field(default_factory=lambda: _env("CLAUDE_MODEL", "claude-opus-5-5"))
    # Low effort keeps the gap between the caller speaking and the agent answering short.
    effort: str = field(default_factory=lambda: _env("CLAUDE_EFFORT", "low"))

    twilio_account_sid: str = field(default_factory=lambda: _env("TWILIO_ACCOUNT_SID", "ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"))
    twilio_auth_token: str = field(default_factory=lambda: _env("TWILIO_AUTH_TOKEN"))
    twilio_number: str = field(default_factory=lambda: _env("TWILIO_NUMBER", "+61200000000"))
    public_base_url: str = field(default_factory=lambda: _env("PUBLIC_BASE_URL", "https://voice.example.com"))
    tts_voice: str = field(default_factory=lambda: _env("TTS_VOICE", "Polly.Olivia-Neural"))
    # Where "put me through to a person" goes. Empty means take a message instead.
    human_transfer_number: str = field(default_factory=lambda: _env("HUMAN_TRANSFER_NUMBER"))

    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST", "smtp.example.com"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    email_from: str = field(default_factory=lambda: _env("EMAIL_FROM", "voice-agent@vigilmyid.example"))
    team_email: str = field(default_factory=lambda: _env("TEAM_EMAIL", "team@vigilmyid.example"))
    complaints_email: str = field(default_factory=lambda: _env("COMPLAINTS_EMAIL", ""))

    db_path: str = field(default_factory=lambda: _env("VOICE_DB", "voice_agent.db"))
    outbox_dir: str = field(default_factory=lambda: _env("VOICE_OUTBOX", "outbox"))
    admin_token: str = field(default_factory=lambda: _env("ADMIN_TOKEN"))
    # Browser voice demo at /demo?key=...; off unless a key is set.
    demo_key: str = field(default_factory=lambda: _env("DEMO_KEY"))
    # Realistic voice for the browser demo (ElevenLabs). Blank key = browser's own voice.
    elevenlabs_api_key: str = field(default_factory=lambda: _env("ELEVENLABS_API_KEY"))
    elevenlabs_voice_id: str = field(default_factory=lambda: _env("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM"))
    elevenlabs_model: str = field(default_factory=lambda: _env("ELEVENLABS_MODEL", "eleven_flash_v2_5"))
    # Send real emails even while VOICE_DRY_RUN is on (calls and texts stay off).
    email_live: bool = field(default_factory=lambda: _flag("EMAIL_LIVE", False))
    # DNCR wash results file (CSV of numbers registered on the Do Not Call Register).
    dncr_file: str = field(default_factory=lambda: _env("DNCR_FILE", ""))

    @property
    def complaints_to(self):
        return self.complaints_email or self.team_email
