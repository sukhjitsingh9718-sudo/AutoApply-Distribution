"""Application configuration and settings models.

Implements: FR-001 (data directory), FR-003 (configuration model),
            NFR-QW1 (keyring integration).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Keyring helpers — lazy-checked, encrypted Windows fallback
# ---------------------------------------------------------------------------

_keyring_available: bool | None = None  # lazy-init sentinel
KEYRING_SERVICE = "autoapply"
KEYRING_KEY_NAME = "llm_api_key"


def _check_keyring() -> bool:
    """Return True if the OS keyring backend is usable. Result is cached."""
    global _keyring_available
    if _keyring_available is not None:
        return _keyring_available
    try:
        import keyring

        keyring.get_password(KEYRING_SERVICE, "__probe__")
        _keyring_available = True
    except Exception:
        _logger.warning("keyring unavailable — using encrypted Windows fallback or manual re-entry")
        _keyring_available = False
    return _keyring_available


class CandidateFact(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    section: Literal[
        "summary", "experience", "skills", "education", "certification", "project", "achievement"
    ]
    text: str = Field(min_length=1, max_length=4000)
    verified: bool = False
    source_document: str | None = None
    source_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def require_content(self):
        if not self.text.strip():
            raise ValueError("Source fact must contain meaningful text")
        return self


class PersonalizationConfig(BaseModel):
    mode: Literal["legacy", "static", "automatic", "rules", "local_ai"] = "legacy"
    model: str = Field(default="qwen3:8b", pattern=r"^[a-zA-Z0-9_.:-]{1,100}$")
    timeout_seconds: int = Field(default=120, ge=5, le=300)
    daily_limit: int = Field(default=20, ge=0, le=200)
    max_pages: int = Field(default=2, ge=1, le=4)
    font: Literal["Helvetica", "Times-Roman", "Courier"] = "Helvetica"
    font_size: int = Field(default=10, ge=9, le=12)
    template: Literal["classic", "compact", "original", "reconstructed"] = "classic"
    pipeline: Literal["selection", "grounded", "sections", "hybrid"] = "selection"
    retrieval_mode: Literal["deterministic", "semantic"] = "semantic"
    retrieval_bullets_per_role: int = Field(default=4, ge=1, le=8)
    daily_use_verified_hybrid: bool = True
    hybrid_local_rank: bool = False
    section_timeout_seconds: int = Field(default=60, ge=5, le=120)
    section_budget_seconds: int = Field(default=240, ge=20, le=300)
    rewrite_strategy: Literal["anchored", "conservative"] = "anchored"
    section_context_tokens: Literal[2048, 4096] = 2048
    context_chars: int = Field(default=8500, ge=2000, le=10000)
    original_template_path: str | None = None
    docx_converter_path: str | None = None


class UserProfile(BaseModel):
    first_name: str
    last_name: str
    email: str
    phone_country_code: str = "+1"
    phone: str
    address_line1: str = ""
    address_line2: str = ""
    city: str
    state: str
    zip_code: str = ""
    country: str = "United States"
    bio: str
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    fallback_resume_path: str | None = None
    screening_answers: dict = {}
    master_facts: list[CandidateFact] = Field(default_factory=list, max_length=250)
    skills: list[str] = []
    years_experience: float | None = Field(default=None, ge=0, le=80)

    # Backward-compatible property — used by AI engine prompts and Lever/Indeed
    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    # Backward-compatible property — formatted location string
    @property
    def location(self) -> str:
        parts = [self.city, self.state]
        loc = ", ".join(p for p in parts if p)
        if self.country and self.country != "United States":
            loc = f"{loc}, {self.country}" if loc else self.country
        return loc

    # Full phone with country code
    @property
    def phone_full(self) -> str:
        phone = self.phone.strip()
        if phone and self.phone_country_code and not phone.startswith("+"):
            return f"{self.phone_country_code}{phone}"
        return phone

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_fields(cls, data):
        """Accept old config format with full_name and location strings."""
        if isinstance(data, dict):
            # Migrate full_name → first_name + last_name
            if "full_name" in data and "first_name" not in data:
                parts = data.pop("full_name", "").split(None, 1)
                data["first_name"] = parts[0] if parts else ""
                data["last_name"] = parts[1] if len(parts) > 1 else ""
            # Migrate location → city + state
            if "location" in data and "city" not in data:
                loc = data.pop("location", "")
                parts = [p.strip() for p in loc.split(",")]
                data["city"] = parts[0] if parts else ""
                data["state"] = parts[1] if len(parts) > 1 else ""
                if len(parts) > 2:
                    data["country"] = parts[2]
        return data


class ResumeOption(BaseModel):
    name: str
    path: str
    job_categories: list[str] = []
    keywords: list[str] = []
    enabled: bool = True
    experience_years: float | None = Field(default=None, ge=0, le=80)
    required_keywords: list[str] = []


class SearchCriteria(BaseModel):
    job_titles: list[str]
    locations: list[str]
    remote_only: bool = False
    require_profile_match: bool = False
    priority_keywords: list[str] = []
    salary_min: int | None = None
    keywords_include: list[str] = []
    keywords_exclude: list[str] = []
    experience_levels: list[str] = ["mid", "senior"]
    enforce_experience_levels: bool = False
    remote_scope: Literal["any", "worldwide", "india"] = "any"
    job_categories: list[str] = []
    strict_salary: bool = False
    salary_currency: Literal["USD", "INR", "EUR", "GBP"] = "USD"
    allow_unknown_salary: bool = True
    employer_boards: dict[str, list[str]] = {}
    max_results_per_search: int = Field(default=100, ge=1, le=500)
    public_remote_boards: list[Literal["remotive", "jobicy", "himalayas", "remoteok"]] = []
    public_api_pages: int = Field(default=1, ge=1, le=3)
    enrich_eligibility: bool = False
    enrichment_limit: int = Field(default=20, ge=0, le=200)
    prefer_recent: bool = True
    matching_mode: Literal["strict", "broad"] = "strict"
    strong_match_score: int = Field(default=75, ge=0, le=100)
    potential_match_score: int = Field(default=55, ge=0, le=100)
    opportunity_weights: dict[Literal["qualification", "skills", "experience", "geography", "remote", "compensation", "credibility", "freshness", "feasibility", "effort", "response"], int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_match_bands(self):
        if any(not 0 <= weight <= 10 for weight in self.opportunity_weights.values()):
            raise ValueError("Opportunity weights must be between zero and ten")
        if self.potential_match_score > self.strong_match_score:
            raise ValueError("Potential threshold must not exceed strong threshold")
        return self


class RoleSearchProfile(BaseModel):
    name: str
    criteria: SearchCriteria
    min_match_score: int = Field(default=75, ge=0, le=100)

    @model_validator(mode="after")
    def valid_preferences(self):
        if self.criteria.salary_min is not None and self.criteria.salary_min < 0:
            raise ValueError("Salary minimum cannot be negative")
        if any(
            level not in {"entry", "mid", "senior", "lead", "executive", "intern"}
            for level in self.criteria.experience_levels
        ):
            raise ValueError("Choose supported experience levels")
        return self


class ScheduleConfig(BaseModel):
    enabled: bool = False
    days_of_week: list[str] = ["mon", "tue", "wed", "thu", "fri"]
    start_time: str = "09:00"  # HH:MM in 24-hour local time
    end_time: str = "17:00"  # HH:MM in 24-hour local time


class LLMConfig(BaseModel):
    provider: str = ""  # "anthropic" | "openai" | "google" | "deepseek"
    api_key: str = ""
    model: str = ""  # Empty = use default for provider
    api_key_saved: bool | None = None


class ResumeReuseConfig(BaseModel):
    """Configuration for smart resume reuse via Knowledge Base assembly."""

    enabled: bool = True
    min_score: float = 0.60
    min_experience_bullets: int = 6
    scoring_method: str = "auto"  # "tfidf" | "onnx" | "auto"
    cover_letter_strategy: str = "generate"  # "generate" | "template"


class LatexConfig(BaseModel):
    """Configuration for LaTeX resume compilation."""

    template: str = "classic"  # template name in templates/latex/
    font_family: str = "helvetica"  # helvetica, times, palatino
    font_size: int = 11  # 10, 11, 12
    margin: str = "0.75in"


class BotConfig(BaseModel):
    enabled_platforms: list[str] = ["linkedin", "indeed"]
    min_match_score: int = 75
    max_applications_per_day: int = Field(default=50, ge=0, le=1000)
    delay_between_applications_seconds: int = Field(default=45, ge=0)
    search_interval_seconds: int = Field(default=1800, ge=0)
    dry_run: bool = True
    apply_mode: str = "full_auto"  # "full_auto" | "review" | "watch"
    watch_mode: bool = False  # Deprecated: use apply_mode instead
    cover_letter_enabled: bool = True
    cover_letter_template: str = ""
    schedule: ScheduleConfig = ScheduleConfig()


class DiscoveryPlan(BaseModel):
    enabled: bool = False
    generate_shortlist: bool = False
    max_cvs_per_run: int = Field(default=3, ge=1, le=50)
    cv_batch_budget_seconds: int | None = Field(default=None, ge=60, le=1200)
    daily_time: str = Field(default="09:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    cooldown_minutes: int = Field(default=60, ge=15, le=1440)
    distributed: bool = False
    daily_end: str = Field(default="22:00", pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    batch_interval_minutes: int = Field(default=30, ge=15, le=120)
    max_cvs_per_day: int = Field(default=50, ge=1, le=50)
    initial_batch_size: int = Field(default=4, ge=3, le=5)

    @model_validator(mode="after")
    def valid_operating_window(self):
        if self.distributed and self.daily_end <= self.daily_time:
            raise ValueError("The operating window must end after its start on the same India date")
        return self


class AppConfig(BaseModel):
    profile: UserProfile
    search_criteria: SearchCriteria
    bot: BotConfig = BotConfig()
    llm: LLMConfig = LLMConfig()
    resume_reuse: ResumeReuseConfig = ResumeReuseConfig()
    latex: LatexConfig = LatexConfig()
    personalization: PersonalizationConfig = PersonalizationConfig()
    resumes: list[ResumeOption] = []
    search_profiles: dict[str, RoleSearchProfile] = {}
    active_search_profile: str | None = None
    discovery_plan: DiscoveryPlan = DiscoveryPlan()
    company_blacklist: list[str] = []
    version: str = "2.0"


def get_data_dir() -> Path:
    """Return the local data root, optionally isolated for portable use or tests."""
    override = os.environ.get("AUTOAPPLY_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".autoapply"


def load_config() -> AppConfig | None:
    config_path = get_data_dir() / "config.json"
    if not config_path.exists():
        return None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        config = AppConfig(**data)
    except (ValueError, OSError):
        backup = config_path.with_suffix(".last-good.json")
        if not backup.exists():
            raise
        config = AppConfig(**json.loads(backup.read_text(encoding="utf-8")))
        _logger.warning("Recovered last known good profile")

    from core.secret_store import PREFIX, SecretStorageError, unprotect
    from core.standalone import local_only

    if local_only():
        # Do not decrypt or retrieve paid credentials in the standalone process.
        config.llm.provider = "ollama"
        config.llm.model = config.personalization.model
        config.llm.api_key = ""
        config.llm.api_key_saved = False
    disk_key = config.llm.api_key
    if disk_key.startswith(PREFIX):
        try:
            config.llm.api_key = unprotect(disk_key)
        except SecretStorageError:
            config.llm.api_key = ""
            _logger.warning("Saved API credential locked; re-entry required")
    elif not disk_key and config.llm.api_key_saved is not False and _check_keyring():
        try:
            import keyring

            stored_key = keyring.get_password(KEYRING_SERVICE, KEYRING_KEY_NAME)
            if stored_key:
                config.llm.api_key = stored_key
        except Exception:
            _logger.warning("Credential service unavailable; re-entry may be required")
    if (disk_key and not disk_key.startswith(PREFIX)) or any(
        _sensitive_answer(k) and isinstance(v, str) and v and not v.startswith(PREFIX)
        for k, v in config.profile.screening_answers.items()
    ):
        # Immediately migrate legacy plaintext, without copying it to backups.
        save_config(config)
    from core.redaction import register_secret
    from core.secret_store import PREFIX, unprotect

    for key, value in config.profile.screening_answers.items():
        if _sensitive_answer(key) and isinstance(value, str) and value.startswith(PREFIX):
            try:
                config.profile.screening_answers[key] = unprotect(value)
                register_secret(config.profile.screening_answers[key])
            except SecretStorageError:
                config.profile.screening_answers[key] = ""
    register_secret(config.llm.api_key)
    return config


def save_config(config: AppConfig) -> None:
    from core.redaction import register_secret
    from core.secret_store import protect

    plain = config.llm.api_key
    register_secret(plain)
    config.llm.api_key_saved = bool(plain)
    protected = ""
    if plain:
        try:
            if not _check_keyring():
                raise RuntimeError("Keyring unavailable")
            import keyring

            keyring.set_password(KEYRING_SERVICE, KEYRING_KEY_NAME, plain)
        except Exception:
            protected = protect(plain)  # raises before any plaintext file write
    try:
        config.llm.api_key = protected
        _save_config_raw(config)
    finally:
        config.llm.api_key = plain


def _sensitive_answer(key: str) -> bool:
    return any(word in key.lower() for word in ("password", "secret", "api_key", "token"))


def _save_config_raw(config: AppConfig, strip_api_key: bool = False) -> None:
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    config_path = data_dir / "config.json"
    dump = config.model_dump()
    from core.redaction import register_secret
    from core.secret_store import PREFIX, protect

    for key, value in dump["profile"]["screening_answers"].items():
        if (
            _sensitive_answer(key)
            and value
            and isinstance(value, str)
            and not value.startswith(PREFIX)
        ):
            register_secret(value)
            dump["profile"]["screening_answers"][key] = protect(value)
    if strip_api_key:
        dump.get("llm", {})["api_key"] = ""
    import tempfile

    # Replace atomically so an interruption cannot truncate the saved profile.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=data_dir, suffix=".tmp", delete=False
        ) as f:
            temporary = Path(f.name)
            json.dump(dump, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        from core.filesystem import atomic_replace

        atomic_replace(temporary, config_path)
        # Atomically retain a second complete protected copy for recovery.
        backup = config_path.with_suffix(".last-good.json")
        backup_temp = backup.with_suffix(".tmp")
        backup_temp.write_text(json.dumps(dump, indent=2), encoding="utf-8")
        atomic_replace(backup_temp, backup)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def is_first_run() -> bool:
    return not (get_data_dir() / "config.json").exists()
