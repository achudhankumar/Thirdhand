"""Thirdhand ASGI application. Run a single worker with a persistent inbox volume."""

import asyncio
import html
import json
import logging
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pathlib import Path

from config.settings import get_settings
from database.astra_db import AstraMemory
from database.inbox import Inbox, LostLease
from routers.simulator import router as simulator_router
from routers.webhook import router
from services.jobs import JobContext, current_job
from services.llm_orchestrator import LLMOrchestrator
from services.outbound import SendPolicyError
from services.tools.booking_tool import BookingTool, BookingUncertain
from services.tools.local_scout_tool import LocalScoutTool
from services.tools.shopping_tool import ShoppingTool
from services.tools.transit_tool import TransitTool
from services.whatsapp_client import WhatsAppClient

logger = logging.getLogger(__name__)


class _JsonLogFormatter(logging.Formatter):
    """Structured single-line JSON log formatter without secret/PII leakage."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """Configure structured JSON logging on the root logger."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(_JsonLogFormatter())
    root.handlers.clear()
    root.addHandler(handler)
    # HTTP client logs can include private IDs in query strings.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "openai", "astrapy"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def _renew_lease(inbox, item, handler):
    try:
        while True:
            await asyncio.sleep(max(1, inbox.lease_seconds / 3))
            await inbox.renew(item["id"], item["lease_token"])
    except Exception:
        handler.cancel()
        raise


async def _process_message(app, message):
    now = time.time()
    if not 0 <= now - min(float(message.get("timestamp", 0)), now) < 86400:
        raise SendPolicyError("Incoming job expired; external actions were not run")
    await app.state.orchestrator.handle_message(message)


async def run_worker(app: FastAPI, stop: asyncio.Event) -> None:
    inbox = app.state.inbox
    cleanup_at = 0
    while not stop.is_set():
        try:
            if time.monotonic() >= cleanup_at:
                await inbox.cleanup()
                cleanup_at = time.monotonic() + 3600
            await inbox.dispatch_due()
            item = await inbox.claim()
            if item is None:
                try:
                    await asyncio.wait_for(stop.wait(), 0.05)
                except TimeoutError:
                    pass
                continue
            message = item["message"]
            context = current_job.set(
                JobContext(
                    inbox,
                    item["id"],
                    item["lease_token"],
                    message.get("from", ""),
                    min(float(message.get("timestamp", 0)), time.time()),
                )
            )
            handler = asyncio.create_task(_process_message(app, message))
            heartbeat = asyncio.create_task(_renew_lease(inbox, item, handler))
            success, review, error = False, False, None
            try:
                async with asyncio.timeout(
                    app.state.settings.processing_timeout_seconds
                ):
                    await handler
                success = True
            except SendPolicyError:
                review, error = False, "send_policy_blocked"
            except BookingUncertain as exc:
                review, error = True, type(exc).__name__
                logger.error("Booking checkout needs operator review (%s)", error)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                error = "lease_renewal_failed"
            except Exception as exc:
                error = type(exc).__name__
                logger.error("Message processing failed (%s)", error, exc_info=True)
            finally:
                handler.cancel()
                heartbeat.cancel()
                await asyncio.gather(handler, heartbeat, return_exceptions=True)
                current_job.reset(context)
            try:
                await inbox.finish(
                    item["id"], success, item["lease_token"], review=review, error=error
                )
            except LostLease:
                logger.warning("Stale worker result ignored")
        except Exception as exc:
            logger.error("Inbox worker failed (%s)", type(exc).__name__)
            await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_startup()
    configure_logging(settings.log_level)
    memory = AstraMemory(settings)
    await memory.initialize()
    inbox = Inbox(
        settings.inbox_path, settings.inbox_max_pending, settings.job_lease_seconds
    )
    await inbox.initialize()
    async with httpx.AsyncClient(
        timeout=settings.http_timeout_seconds,
        follow_redirects=False,
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    ) as client:
        whatsapp = WhatsAppClient(settings, client, inbox)
        orchestrator = LLMOrchestrator(
            settings,
            memory,
            whatsapp,
            TransitTool(settings, client),
            BookingTool(settings, memory),
            ShoppingTool(client),
            LocalScoutTool(settings, client),
        )
        orchestrator.global_features.inbox = inbox
        app.state.settings = settings
        app.state.inbox = inbox
        app.state.memory = memory
        app.state.orchestrator = orchestrator
        if settings.enable_simulator:
            from routers.simulator import initialize_simulator

            app.state.simulator_orchestrator = await initialize_simulator(
                settings, client
            )
        stop = asyncio.Event()
        worker = asyncio.create_task(run_worker(app, stop))
        app.state.worker = worker
        try:
            yield
        finally:
            stop.set()
            try:
                await asyncio.wait_for(worker, 250)
            except TimeoutError:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
            if orchestrator.client is not None:
                await orchestrator.client.close()
            simulator = getattr(app.state, "simulator_orchestrator", None)
            if simulator is not None and simulator.client is not None:
                await simulator.client.close()


app = FastAPI(title="Thirdhand", version="1.1.0", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
async def health():
    inbox = getattr(app.state, "inbox", None)
    paused = False
    if inbox is not None and hasattr(inbox, "is_paused"):
        try:
            paused = await inbox.is_paused()
        except Exception:
            paused = False
    return {
        "status": "ok",
        "agent": "Thirdhand",
        "live": True,
        "paused": paused,
    }


@app.get("/ready")
async def ready():
    worker = getattr(app.state, "worker", None)
    worker_alive = worker is not None and not worker.done()
    inbox = getattr(app.state, "inbox", None)
    sqlite_ok = False
    paused = False
    queue_summary: dict[str, int] = {}
    if inbox is not None:
        try:
            if hasattr(inbox, "get_admin_status"):
                status = await inbox.get_admin_status()
                paused = bool(status.get("paused", False))
                queue_summary = dict(status.get("counts") or {})
            else:
                queue_summary = await inbox.counts()
            sqlite_ok = True
        except Exception:
            sqlite_ok = False
    healthy = worker_alive and sqlite_ok
    return JSONResponse(
        {
            "ready": healthy,
            "sqlite_ok": sqlite_ok,
            "worker_alive": worker_alive,
            "paused": paused,
            "queue": queue_summary,
        },
        status_code=200 if healthy else 503,
    )


@app.get("/media/{filename}")
async def get_media_file(filename: str):
    safe_name = Path(filename).name
    target = Path("data/generated_diagrams") / safe_name
    if not target.exists():
        raise HTTPException(404, "Media file not found")
    media_type = "image/jpeg" if safe_name.endswith((".jpg", ".jpeg")) else "image/png"
    return FileResponse(target, media_type=media_type)


def _oauth_html_page(title: str, message: str) -> str:
    safe_title = html.escape(title)
    safe_message = html.escape(message)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{safe_title}</title></head>"
        "<body style='font-family:sans-serif;max-width:520px;margin:48px auto;padding:0 16px;'>"
        f"<h2>{safe_title}</h2><p>{safe_message}</p>"
        "</body></html>"
    )


@app.get("/oauth/google/callback", response_class=HTMLResponse)
async def google_oauth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    from services.integrations.google_oauth import exchange_code, verify_oauth_state

    if error:
        logger.warning("Google OAuth callback returned error=%s", error)
        return HTMLResponse(
            _oauth_html_page(
                "Google Authorization Cancelled",
                "Google authorization was not completed. Please try again from WhatsApp.",
            ),
            status_code=400,
        )

    settings = request.app.state.settings
    payload = verify_oauth_state(state or "", settings)
    if not payload:
        return HTMLResponse(
            _oauth_html_page(
                "Invalid OAuth State",
                "This authorization link is invalid or expired. Please request a new link in WhatsApp.",
            ),
            status_code=400,
        )

    if not code or not code.strip():
        return HTMLResponse(
            _oauth_html_page(
                "Missing Authorization Code",
                "Google did not return an authorization code. Please try again from WhatsApp.",
            ),
            status_code=400,
        )

    orchestrator = getattr(request.app.state, "orchestrator", None)
    http_client = getattr(orchestrator, "client", None)
    result = await exchange_code(code, settings, http_client=http_client)
    if result.get("status") != "success" or not isinstance(result.get("tokens"), dict):
        status_code = 503 if result.get("status") == "unsupported" else 400
        return HTMLResponse(
            _oauth_html_page(
                "Google Connection Failed",
                str(result.get("message") or "Could not complete Google authorization."),
            ),
            status_code=status_code,
        )

    memory = getattr(request.app.state, "memory", None) or getattr(
        orchestrator, "memory", None
    )
    if memory is None:
        return HTMLResponse(
            _oauth_html_page(
                "Storage Unavailable",
                "Session storage is temporarily unavailable. Please try again later.",
            ),
            status_code=503,
        )

    await memory.update_profile(
        payload["user_id"], {"google_oauth": result["tokens"]}
    )
    return HTMLResponse(
        _oauth_html_page(
            "Google Connected",
            "Your Google account is connected. You can return to WhatsApp now.",
        ),
        status_code=200,
    )


app.include_router(simulator_router)
