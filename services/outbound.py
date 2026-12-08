"""Durable outgoing intent and conservative ambiguous-send quarantine."""

import asyncio
import json
import logging
import time
import uuid

import httpx

from database.inbox import LostLease
from services.http import UpstreamError
from services.jobs import current_job

logger = logging.getLogger(__name__)

_RETRYABLE_HTTP_STATUSES = frozenset({429, 502, 503})
_SAFE_RETRY_NETWORK_TYPES = (httpx.ConnectTimeout, httpx.ConnectError)
_AMBIGUOUS_TIMEOUT_TYPES = (
    TimeoutError,
    httpx.ReadTimeout,
    httpx.WriteTimeout,
    httpx.PoolTimeout,
)


def _is_retryable(exc: BaseException) -> bool:
    """Return True only for transient errors where delivery was not accepted."""
    if isinstance(exc, _SAFE_RETRY_NETWORK_TYPES):
        return True
    if isinstance(exc, _AMBIGUOUS_TIMEOUT_TYPES):
        return False
    code = getattr(exc, "http_status", None)
    return isinstance(code, int) and code in _RETRYABLE_HTTP_STATUSES


class DeliveryUncertain(UpstreamError):
    """Provider may have accepted this message; automatic repetition is unsafe."""


class SendPolicyError(UpstreamError):
    """No trusted customer-service window for a free-form send."""


class Outbound:
    def __init__(
        self,
        inbox,
        *,
        max_retries: int = 0,
        base_delay: float = 0.5,
        max_delay: float = 8.0,
    ):
        self.inbox = inbox
        self.max_retries = max(0, max_retries)
        self.base_delay = max(0.0, base_delay)
        self.max_delay = max(0.0, max_delay)

    async def send(
        self,
        recipient,
        payload,
        operation,
        *,
        max_retries: int | None = None,
    ):
        job = current_job.get()
        if job is None or job.inbox is not self.inbox or recipient != job.sender:
            raise SendPolicyError("A trusted incoming job is required for delivery")
        if not 0 <= time.time() - job.customer_time < 86400:
            raise SendPolicyError("Customer-service window expired; no message sent")
        sequence = job.sequence
        job.sequence += 1
        serialized = json.dumps(payload, sort_keys=True)

        def begin():
            with self.inbox._connection() as db:
                db.execute("BEGIN IMMEDIATE")
                self.inbox.assert_lease(db, job.job_id, job.lease_token)
                row = db.execute(
                    "SELECT * FROM outbound WHERE job_id=? AND sequence=?",
                    (job.job_id, sequence),
                ).fetchone()
                if row:
                    if row["payload"] != serialized or row["recipient"] != recipient:
                        raise DeliveryUncertain(
                            "Outgoing replay differs from recorded intent"
                        )
                    if row["provider_id"]:
                        return row["id"], json.loads(row["response"])
                    if row["state"] != "prepared":
                        raise DeliveryUncertain("Prior delivery needs operator review")
                    identity = row["id"]
                else:
                    identity = uuid.uuid4().hex
                    db.execute(
                        "INSERT INTO outbound(id,job_id,sequence,recipient,payload,state,created,updated) VALUES(?,?,?,?,?,'prepared',?,?)",
                        (
                            identity,
                            job.job_id,
                            sequence,
                            recipient,
                            serialized,
                            time.time(),
                            time.time(),
                        ),
                    )
                db.execute(
                    "UPDATE outbound SET state='sending',updated=? WHERE id=?",
                    (time.time(), identity),
                )
                return identity, None

        identity, previous = await asyncio.to_thread(begin)
        if previous is not None:
            return previous
        retries = self.max_retries if max_retries is None else max(0, max_retries)
        attempt = 0
        while True:
            try:
                if attempt > 0:
                    await self.inbox.check_lease(job.job_id, job.lease_token)
                result = await operation()
                provider_id = result.get("messages", [{}])[0].get("id")
                if not isinstance(provider_id, str) or not 1 <= len(provider_id) <= 256:
                    raise DeliveryUncertain(
                        "Provider acceptance did not contain a message ID"
                    )
                break
            except LostLease:
                raise
            except (Exception, asyncio.CancelledError) as exc:
                if (
                    not isinstance(exc, asyncio.CancelledError)
                    and attempt < retries
                    and _is_retryable(exc)
                ):
                    delay = min(self.max_delay, self.base_delay * (2**attempt))
                    attempt += 1
                    logger.warning(
                        "Retrying transient outbound failure (attempt=%d/%d, error=%s)",
                        attempt,
                        retries,
                        getattr(exc, "http_status", type(exc).__name__),
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                code = getattr(exc, "http_status", None)
                rejected = isinstance(code, int) and 400 <= code < 500 and code != 408
                error_code = "http_" + str(code) if code else type(exc).__name__

                def failed():
                    with self.inbox._connection() as db:
                        db.execute(
                            "UPDATE outbound SET state=?,error_code=?,updated=? WHERE id=?",
                            (
                                "rejected" if rejected else "uncertain",
                                error_code,
                                time.time(),
                                identity,
                            ),
                        )

                await asyncio.shield(asyncio.to_thread(failed))
                if isinstance(exc, asyncio.CancelledError):
                    raise
                if rejected:
                    raise UpstreamError(
                        "Provider rejected delivery; retained for review"
                    ) from None
                raise DeliveryUncertain(
                    "Delivery outcome unknown; automatic repetition disabled"
                ) from None

        def accepted():
            with self.inbox._connection() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "UPDATE outbound SET state='accepted',provider_id=?,response=?,updated=? WHERE id=?",
                    (provider_id, json.dumps(result), time.time(), identity),
                )
                self.inbox.reconcile(db, provider_id)

        await asyncio.to_thread(accepted)
        return result
