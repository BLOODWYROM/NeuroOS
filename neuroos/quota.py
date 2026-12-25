"""Durable, atomic per-workspace admission quotas (UTC days).

Remote cost is a conservative operator-priced estimate, not a provider bill.
Reservations are never refunded on uncertainty or process failure.
"""
from dataclasses import dataclass
from decimal import Decimal
from datetime import datetime, timezone


class QuotaExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class ModelBudget:
    local_calls: int = 1000
    remote_calls: int = 100
    remote_usd: Decimal | None = None

    def __post_init__(self):
        if any(type(n) is not int or not 0 <= n <= 100_000 for n in (self.local_calls, self.remote_calls)):
            raise ValueError("Daily model call limits must be integers from 0 to 100000")
        if self.remote_usd is not None and (not isinstance(self.remote_usd, Decimal) or not self.remote_usd.is_finite() or not 0 <= self.remote_usd <= 100_000):
            raise ValueError("Invalid estimated daily remote spend limit")

    @staticmethod
    def day():
        return datetime.now(timezone.utc).date().isoformat()

    def _ensure(self, db, day):
        db.execute("INSERT OR IGNORE INTO model_budget(day) VALUES(?)", (day,))

    def reserve_call(self, store, model):
        remote = isinstance(model, str) and model.startswith("openai:")
        column = "remote_calls" if remote else "local_calls"
        limit = self.remote_calls if remote else self.local_calls
        day = self.day()
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure(db, day)
            if not db.execute(f"UPDATE model_budget SET {column}={column}+1 WHERE day=? AND {column}<?", (day, limit)).rowcount:
                raise QuotaExceeded(f"Daily {'remote' if remote else 'local'} model request quota reached (UTC)")

    def reserve_cost(self, store, estimate):
        if self.remote_usd is None:
            return
        if not isinstance(estimate, Decimal) or not estimate.is_finite() or estimate < 0:
            raise QuotaExceeded("Remote price reservation is unavailable")
        day = self.day()
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._ensure(db, day)
            previous = Decimal(db.execute("SELECT reserved_usd FROM model_budget WHERE day=?", (day,)).fetchone()[0])
            if previous + estimate > self.remote_usd:
                raise QuotaExceeded("Estimated daily remote model spending limit reached (UTC)")
            db.execute("UPDATE model_budget SET reserved_usd=? WHERE day=?", (str(previous + estimate), day))
