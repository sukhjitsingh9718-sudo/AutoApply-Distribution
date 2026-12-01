
"""Application-specific employer policy review registry."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

POLICY_UNKNOWN = "unknown"
POLICY_ALLOWED = "reviewed_no_restriction"
POLICY_RESTRICTED = "applicant_authored"

MAX_REVIEW_AGE = 7 * 24 * 60 * 60

RESTRICTIONS = re.compile(
    r"(?:your|their|his|her|one.s) own words|"
    r"without (?:any |external )?assistance|"
    r"without (?:using )?(?:generative )?AI|"
    r"AI (?:tools |assistance )?(?:is |are )?(?:not allowed|not permitted|prohibited)|"
    r"must (?:personally |independently )?(?:write|complete|answer)|"
    r"no outside help|"
    r"AI[- ]assisted.*(?:not allowed|prohibited)|"
    r"without (?:the use of )?ai|"
    r"do not use (?:generative )?ai|"
    r"no (?:generative )?ai|"
    r"ai.generated.*(?:prohibited|not permitted)|"
    r"artificial intelligence.*(?:prohibited|not permitted)|"
    r"must be written by you|"
    r"without assistance",
    re.I
)



# PHASE25M_POLICY_WINDOWS_REPAIR
@contextmanager
def managed_connection(*args, **kwargs):
    conn = sqlite3.connect(*args, **kwargs)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


class EmployerPolicyRegistry:

    def __init__(self, profile_root):

        self.path = (
            Path(profile_root).resolve()
            / "rag-policy"
            / "employer-policy.db"
        )

    @staticmethod
    def valid_url(url):

        if not isinstance(url, str):
            return False

        try:
            parsed = urlsplit(url)

            return (
                parsed.scheme == "https"
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and not parsed.fragment
            )

        except ValueError:
            return False

    @staticmethod
    def digest(value):

        return hashlib.sha256(
            json.dumps(
                value,
                sort_keys=True,
                ensure_ascii=False,
                default=str
            ).encode("utf-8")
        ).hexdigest()

    @classmethod
    def form_digest(cls, observed):

        fields = observed.get("fields")

        if not isinstance(fields, list) or not fields:
            raise ValueError("Missing form metadata")

        schema = []

        for field in fields:

            if not isinstance(field, dict):
                raise ValueError("Invalid field metadata")

            metadata = {
                key: field.get(key)
                for key in (
                    "name", "label", "type",
                    "required", "options",
                    "max_length", "min_length",
                    "word_limit", "label_verified",
                    "description", "help_text",
                    "instructions", "applicant_authored"
                )
            }
            metadata.update({key: field[key] for key in ("min_value", "max_value", "step") if field.get(key)})
            schema.append(metadata)

        return cls.digest({
            "fields": schema,
            "instructions": observed.get("instructions"),
            "policy_text": observed.get("policy_text"),
            "applicant_authored":
                observed.get("applicant_authored")
        })

    @staticmethod
    def explicit_restriction(observed):

        if observed.get("applicant_authored"):
            return True

        values = [
            observed.get("instructions", ""),
            observed.get("policy_text", "")
        ]

        for field in observed.get("fields", []):

            if field.get("applicant_authored"):
                return True

            for key in (
                "label", "description",
                "help_text", "instructions"
            ):
                values.append(field.get(key, ""))

        return bool(RESTRICTIONS.search(
            " ".join(str(value) for value in values)
        ))

    def record(
        self,
        url,
        observed,
        policy_text,
        decision,
        confirmed=False
    ):

        if confirmed is not True:
            raise PermissionError(
                "Explicit candidate review required"
            )

        if not self.valid_url(url):
            raise ValueError("Invalid employer URL")

        if decision not in {
            POLICY_ALLOWED,
            POLICY_RESTRICTED
        }:
            raise ValueError("Invalid review decision")

        if not isinstance(policy_text, str):
            raise ValueError("Missing policy evidence")

        policy_text = policy_text.strip()

        if len(policy_text) < 20:
            raise ValueError(
                "Meaningful policy evidence required"
            )

        if decision == POLICY_ALLOWED:

            if observed.get("complete") is not True:
                raise ValueError(
                    "Complete form inspection required"
                )

            if self.explicit_restriction(observed):
                raise PermissionError(
                    "Applicant-authored restriction retained"
                )

            if RESTRICTIONS.search(policy_text):
                raise PermissionError(
                    "Policy evidence contains restrictions"
                )

        schema = self.form_digest(observed)

        self.path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with managed_connection(self.path) as conn:

            conn.execute("""
                CREATE TABLE IF NOT EXISTS reviews (
                    url TEXT PRIMARY KEY,
                    form_digest TEXT NOT NULL,
                    policy_digest TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reviewed_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                )
            """)

            conn.execute("""
                INSERT INTO reviews
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(url) DO UPDATE SET
                    form_digest=excluded.form_digest,
                    policy_digest=excluded.policy_digest,
                    decision=excluded.decision,
                    reviewed_at=excluded.reviewed_at,
                    revoked=0
            """, (
                url,
                schema,
                self.digest(policy_text),
                decision,
                time.time()
            ))

    def resolve(self, url, observed):

        try:

            if self.explicit_restriction(observed):
                return POLICY_RESTRICTED

            if observed.get("complete") is not True:
                return POLICY_UNKNOWN

            if not self.valid_url(url):
                return POLICY_UNKNOWN

            if not self.path.exists():
                return POLICY_UNKNOWN

            schema = self.form_digest(observed)

            with managed_connection(
                self.path.as_uri() + "?mode=ro",
                uri=True
            ) as conn:

                row = conn.execute("""
                    SELECT form_digest, decision,
                           reviewed_at, revoked
                    FROM reviews
                    WHERE url=?
                """, (url,)).fetchone()

            if row is None:
                return POLICY_UNKNOWN

            digest, decision, reviewed_at, revoked = row

            if revoked:
                return POLICY_UNKNOWN

            if decision == POLICY_RESTRICTED:
                return POLICY_RESTRICTED

            age = time.time() - reviewed_at

            if not 0 <= age <= MAX_REVIEW_AGE:
                return POLICY_UNKNOWN

            if digest != schema:
                return POLICY_UNKNOWN

            if decision != POLICY_ALLOWED:
                return POLICY_UNKNOWN

            return POLICY_ALLOWED

        except (
            ValueError, TypeError, KeyError,
            AttributeError, sqlite3.Error, OSError
        ):
            return POLICY_UNKNOWN

    def revoke(self, url, confirmed=False):

        if confirmed is not True:
            raise PermissionError(
                "Explicit revocation required"
            )

        if not self.path.exists():
            return

        with managed_connection(self.path) as conn:

            conn.execute("""
                UPDATE reviews
                SET revoked=1
                WHERE url=?
            """, (url,))
