from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


class TruthOwnerAuthorizationError(ValueError):
    """A safe owner-authorization failure without challenge or token content."""


@dataclass(frozen=True)
class TruthOwnerAuthorizationContext:
    ledger_id: str
    revision: int
    action_id: str
    fingerprint: str


@dataclass(frozen=True)
class TruthOwnerChallenge:
    challenge_id: str
    confirmation_text: str
    expires_in_seconds: int

    def to_dict(self) -> dict[str, str | int]:
        return {
            "challenge_id": self.challenge_id,
            "confirmation_text": self.confirmation_text,
            "expires_in_seconds": self.expires_in_seconds,
        }


@dataclass(frozen=True)
class _PendingChallenge:
    context: TruthOwnerAuthorizationContext
    confirmation_text: str
    expires_at: float


@dataclass(frozen=True)
class _PendingToken:
    context: TruthOwnerAuthorizationContext
    expires_at: float


class TruthOwnerAuthorizationManager:
    """Process-local, short-lived, single-use owner authorization.

    Challenges and tokens deliberately have no serialization surface. A process
    restart invalidates every outstanding value.
    """

    def __init__(
        self,
        *,
        lifetime_seconds: int = 120,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 15 <= lifetime_seconds <= 300:
            raise ValueError("owner authorization lifetime is outside the supported range")
        self.lifetime_seconds = lifetime_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._challenges: dict[str, _PendingChallenge] = {}
        self._tokens: dict[str, _PendingToken] = {}

    def _discard_expired(self, now: float) -> None:
        self._challenges = {
            key: value for key, value in self._challenges.items() if value.expires_at > now
        }
        self._tokens = {key: value for key, value in self._tokens.items() if value.expires_at > now}

    def issue(self, context: TruthOwnerAuthorizationContext) -> TruthOwnerChallenge:
        now = self._clock()
        challenge_id = secrets.token_urlsafe(24)
        confirmation_text = f"CONFIRM {secrets.token_hex(3).upper()}"
        with self._lock:
            self._discard_expired(now)
            self._challenges[challenge_id] = _PendingChallenge(
                context=context,
                confirmation_text=confirmation_text,
                expires_at=now + self.lifetime_seconds,
            )
        return TruthOwnerChallenge(
            challenge_id=challenge_id,
            confirmation_text=confirmation_text,
            expires_in_seconds=self.lifetime_seconds,
        )

    def confirm(self, challenge_id: str, confirmation_text: str) -> str:
        now = self._clock()
        with self._lock:
            self._discard_expired(now)
            pending = self._challenges.pop(challenge_id, None)
            if pending is None or not secrets.compare_digest(
                pending.confirmation_text, confirmation_text
            ):
                raise TruthOwnerAuthorizationError("owner confirmation challenge is invalid")
            token = secrets.token_urlsafe(32)
            self._tokens[token] = _PendingToken(
                context=pending.context,
                expires_at=now + self.lifetime_seconds,
            )
            return token

    def consume(self, token: str | None, context: TruthOwnerAuthorizationContext) -> None:
        now = self._clock()
        with self._lock:
            self._discard_expired(now)
            pending = self._tokens.pop(token, None) if token else None
            if pending is None or pending.context != context:
                raise TruthOwnerAuthorizationError("owner authorization is invalid")

    def discard(self, token: str | None) -> None:
        """Consume a supplied token after any failed owner-decision attempt."""
        if not token:
            return
        now = self._clock()
        with self._lock:
            self._discard_expired(now)
            self._tokens.pop(token, None)
