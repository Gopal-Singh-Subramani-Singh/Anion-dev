"""ARIA FastAPI server.

Endpoints:

    GET  /health
    GET  /api/settings
    GET  /api/memory
    POST /api/memory
    GET  /api/tasks
    POST /api/chat
    POST /api/wake
    WS   /ws/voice

ARIA's voice loop runs over the WebSocket. The HTTP endpoints exist for
introspection, headless tests, and the optional wake listener.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# Make `python server.py` work when run from project root.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from backend import (  # noqa: E402
    actions as actions_mod,
)
from backend import (
    browser as browser_mod,
)
from backend import (
    calendar_access,
    mail_access,
)
from backend import (
    config as config_mod,
)
from backend import (
    llm as llm_mod,
)
from backend import (
    memory as memory_mod,
)
from backend import (
    planner as planner_mod,
)
from backend import (
    proactive as proactive_mod,
)
from backend import (
    prompts as prompts_mod,
)
from backend import (
    safety as safety_mod,
)
from backend import (
    skills as skills_mod,
)
from backend import (
    stream_chunker as stream_chunker_mod,
)
from backend import (
    tts as tts_mod,
)
from backend import (
    vision as vision_mod,
)
from backend import (
    voice_state as voice_state_mod,
)
from backend import (
    work_mode as work_mode_mod,
)

# ── logging ─────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("aria.server")


# ── lifespan ────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = config_mod.get_settings()
    warnings = settings.validate()
    for w in warnings:
        log.warning(w)
    memory_mod.init_db(settings)

    # Pre-warm singletons.
    voice_state_mod.get_voice_state()
    safety_mod.get_safety_gate()
    work_mode_mod.get_work_mode()
    proactive_mod.get_proactive_engine().start()

    # Probe Ollama once at startup so the daemon log makes the integration
    # state obvious. Failure here does NOT prevent ARIA from starting — the
    # /api/health/ollama endpoint is the runtime source of truth.
    try:
        import httpx as _httpx
        async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as _c:
            _r = await _c.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            if _r.status_code < 400:
                _data = _r.json()
                _names = [m.get("name") for m in (_data.get("models") or [])]
                _has = settings.model_name in _names
                log.info(
                    "ollama probe ok url=%s models=%d has_configured=%s",
                    settings.ollama_base_url, len(_names), _has,
                )
            else:
                log.warning(
                    "ollama probe got HTTP %d at %s — model calls will fail",
                    _r.status_code, settings.ollama_base_url,
                )
    except Exception as _err:
        log.warning(
            "ollama probe failed (%s) at %s — ARIA started, but model calls will fail "
            "until Ollama is reachable. Check: systemctl --user status snap.ollama.* "
            "or `ollama serve`.",
            _err.__class__.__name__, settings.ollama_base_url,
        )

    log.info("ARIA server · Ollama Cloud + Gemma 4 31B voice assistant")
    log.info("model=%s | tts=%s | confirmation=%s | automation=%s",
             settings.model_name, settings.tts_provider,
             settings.require_confirmation, settings.allow_system_automation)

    try:
        yield
    finally:
        try:
            await llm_mod.shutdown_llm()
        except Exception:
            pass
        try:
            await browser_mod.shutdown_browser()
        except Exception:
            pass
        try:
            await work_mode_mod.shutdown_work_mode()
        except Exception:
            pass
        try:
            await proactive_mod.shutdown_proactive()
        except Exception:
            pass
        memory_mod.close_db()


app = FastAPI(title="ARIA", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── HTTP endpoints ──────────────────────────────────────────────────────────


@app.get("/health")
async def health() -> dict[str, Any]:
    settings = config_mod.get_settings()
    vs = voice_state_mod.get_voice_state().snapshot()
    return {
        "ok": True,
        "app": settings.app_name,
        "model": settings.model_name,
        "tts": settings.tts_provider,
        "voice_state": vs,
        "time": time.time(),
    }


@app.get("/api/settings")
async def api_settings() -> dict[str, Any]:
    return config_mod.get_settings().public_view()


@app.get("/api/health/ollama")
async def api_health_ollama() -> dict[str, Any]:
    """Probe the configured Ollama endpoint and report reachability.

    This is the daemon's source of truth for "is the model backend up?".
    Returns 200 with ``ok=False`` when unreachable so the systemd unit
    treats ARIA itself as healthy even when Ollama is down.
    """
    import httpx
    settings = config_mod.get_settings()
    base = settings.ollama_base_url.rstrip("/")
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            resp = await client.get(f"{base}/api/tags")
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if resp.status_code >= 400:
                return {
                    "ok": False,
                    "url": base,
                    "status": resp.status_code,
                    "elapsed_ms": elapsed_ms,
                    "error": f"HTTP {resp.status_code}",
                }
            data = resp.json()
            models = [m.get("name") for m in (data.get("models") or [])]
            return {
                "ok": True,
                "url": base,
                "status": resp.status_code,
                "elapsed_ms": elapsed_ms,
                "model_count": len(models),
                "configured_model": settings.model_name,
                "configured_vision_model": settings.vision_model or None,
                "model_present": settings.model_name in models if models else None,
            }
    except Exception as err:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "url": base,
            "elapsed_ms": elapsed_ms,
            "error": f"{err.__class__.__name__}: {err}",
        }


@app.get("/api/memory")
async def api_memory_get(q: str | None = None, limit: int = 20) -> dict[str, Any]:
    if q:
        items = memory_mod.search_memory(q, limit=limit)
    else:
        items = memory_mod.top_memory_digest(limit=limit)
    return {"items": items, "count": len(items)}


@app.post("/api/memory")
async def api_memory_post(payload: dict[str, Any]) -> dict[str, Any]:
    content = (payload or {}).get("content", "")
    importance = int((payload or {}).get("importance", 5))
    source = str((payload or {}).get("source", "user"))
    if not content:
        raise HTTPException(status_code=400, detail="content is required")
    item = memory_mod.add_memory(content, importance=importance, source=source)
    return {"ok": True, "item": item}


@app.get("/api/tasks")
async def api_tasks_get(filter: str = "active") -> dict[str, Any]:
    items = memory_mod.list_tasks(filter)
    return {"items": items, "count": len(items), "filter": filter}


@app.post("/api/chat")
async def api_chat(payload: dict[str, Any]) -> dict[str, Any]:
    text = (payload or {}).get("text", "")
    conversation_id = (payload or {}).get("conversation_id", "default")
    if not text:
        raise HTTPException(status_code=400, detail="text is required")
    result = await _run_turn(text, conversation_id, sender=None)
    return result


@app.post("/api/wake")
async def api_wake(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Optional wake listener entrypoint. Currently just logs the trigger."""
    settings = config_mod.get_settings()
    body = payload or {}
    key = body.get("key") or ""
    if settings.wake_key and key != settings.wake_key:
        raise HTTPException(status_code=401, detail="invalid wake key")
    log.info("wake event source=%s", body.get("source", "unknown"))
    return {"ok": True, "received_at": time.time()}


# ── WebSocket /ws/voice ─────────────────────────────────────────────────────


class WSConnection:
    """Wrap a WebSocket so we can send JSON messages safely."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self._send_lock = asyncio.Lock()
        self.alive = True

    async def send(self, message: dict[str, Any]) -> None:
        if not self.alive:
            return
        async with self._send_lock:
            try:
                await self.ws.send_text(json.dumps(message))
            except Exception as err:
                log.warning("ws send failed: %s", err)
                self.alive = False

    async def emit_state(self, state: str) -> None:
        await self.send({"type": "state", "state": state})


@app.websocket("/ws/voice")
async def ws_voice(ws: WebSocket) -> None:
    await ws.accept()
    conn = WSConnection(ws)

    # Wire work_mode broadcasts to this client.
    async def _sink(event: dict[str, Any]) -> None:
        await conn.send(event)

    work = work_mode_mod.get_work_mode()
    work.add_sink(_sink)

    # Same connection also receives proactive events.
    proactive = proactive_mod.get_proactive_engine()
    proactive.add_sink(_sink)

    try:
        await conn.send({"type": "ready", "app": "ARIA"})
        await conn.emit_state("idle")
        while conn.alive:
            try:
                raw = await ws.receive_text()
            except WebSocketDisconnect:
                break
            try:
                msg = json.loads(raw)
            except Exception:
                await conn.send({"type": "error", "message": "invalid JSON"})
                continue
            await _handle_ws_message(conn, msg)
    finally:
        conn.alive = False
        work.remove_sink(_sink)
        proactive.remove_sink(_sink)


async def _handle_ws_message(conn: WSConnection, msg: dict[str, Any]) -> None:
    mtype = (msg.get("type") or "").strip().lower()
    if mtype == "user_text":
        text = (msg.get("text") or "").strip()
        conversation_id = msg.get("conversation_id") or "default"
        if not text:
            await conn.send({"type": "error", "message": "empty user_text"})
            return
        await _run_turn(text, conversation_id, sender=conn)
    elif mtype == "vision_image":
        # Frontend delivered a captured frame for a pending vision request.
        req_id = (msg.get("id") or "").strip()
        image_b64 = (msg.get("image_b64") or "").strip()
        mime_type = (msg.get("mime_type") or "image/png").strip()
        if not req_id or not image_b64:
            await conn.send({"type": "error", "message": "vision_image missing id or image_b64"})
            return
        ok = await vision_mod.get_vision_registry().resolve(
            req_id, image_b64, mime_type
        )
        if not ok:
            log.info("vision_image arrived for unknown/stale request %s", req_id)
    elif mtype == "vision_capture_failed":
        # Frontend couldn't / wouldn't capture (user denied, error). Cancel
        # the pending request so the action handler can move on.
        req_id = (msg.get("id") or "").strip()
        reason = (msg.get("reason") or "capture_failed").strip()
        if req_id:
            await vision_mod.get_vision_registry().cancel(req_id, reason=reason)
    elif mtype == "ping":
        await conn.send({"type": "pong", "t": time.time()})
    else:
        await conn.send({"type": "error", "message": f"unknown message type: {mtype}"})


# ── core turn pipeline ──────────────────────────────────────────────────────


async def _run_turn(text: str, conversation_id: str,
                    sender: WSConnection | None) -> dict[str, Any]:
    """Execute one user → ARIA turn.

    If ``sender`` is provided, intermediate WebSocket messages are emitted as
    the pipeline progresses. The function still returns a JSON-serializable
    result so /api/chat can use the same path.
    """
    settings = config_mod.get_settings()
    voice = voice_state_mod.get_voice_state()
    gate = safety_mod.get_safety_gate()

    await voice.set("listening", user_text=text)

    # 1. Save user turn.
    memory_mod.save_turn(conversation_id, "user", text)

    # 2. Confirmation flow: if a pending action exists, treat user reply as confirmation.
    pending = gate.get_pending(conversation_id)
    if pending is not None:
        if gate.is_affirmation(text):
            gate.clear_pending(conversation_id)
            await _send(sender, {
                "type": "aria_text",
                "text": "Confirmed. Running it now.",
            })
            await voice.set("speaking", assistant_text="Confirmed. Running it now.")
            memory_mod.save_turn(conversation_id, "assistant", "Confirmed. Running it now.")
            await _execute_action(pending.action, sender, force=True)
            await voice.set("idle")
            return {
                "spoken": "Confirmed. Running it now.",
                "action": pending.action.to_dict(),
                "executed": True,
            }
        if gate.is_denial(text):
            gate.clear_pending(conversation_id)
            spoken = "Cancelled. Nothing was run."
            await _send(sender, {"type": "aria_text", "text": spoken})
            memory_mod.save_turn(conversation_id, "assistant", spoken)
            await voice.set("idle")
            return {"spoken": spoken, "executed": False, "cancelled": True}
        # Otherwise fall through and let the model respond normally.

    # 3. Build prompt context.
    profile = prompts_mod.load_profile(settings)
    digest = memory_mod.top_memory_digest(limit=12)
    recent = memory_mod.recent_conversation(conversation_id, limit=12)
    messages = prompts_mod.build_messages(
        user_text=text,
        profile=profile,
        memory_digest=digest,
        recent_conversation=recent,
        settings=settings,
    )

    await voice.set("thinking")
    await _send(sender, {"type": "state", "state": "thinking"})

    # 4. Call the LLM. When we have a live WebSocket sender, stream tokens
    #    so the user starts hearing speech mid-generation. Action tags are
    #    stripped from the streamed deltas (they're parsed from the full
    #    raw text after the stream completes).
    raw_reply = ""
    streamed = False
    if sender is not None:
        try:
            chunker = stream_chunker_mod.StreamChunker()
            await voice.set("speaking")  # we may start speaking mid-stream
            async for token in llm_mod.get_llm().chat_stream(
                messages, temperature=0.4, max_tokens=350,
            ):
                raw_reply += token
                for chunk in chunker.feed(token):
                    if chunk:
                        await _send(sender, {
                            "type": "aria_text_delta",
                            "text": chunk,
                        })
            remaining, full_clean = chunker.finalize()
            if remaining:
                await _send(sender, {
                    "type": "aria_text_delta",
                    "text": remaining,
                })
            streamed = True
        except Exception as err:
            log.warning("llm stream failed, falling back to non-streaming: %s", err)
            raw_reply = ""  # discard partial
            streamed = False

    if not streamed:
        try:
            raw_reply = await llm_mod.get_llm().chat(
                messages, temperature=0.4, max_tokens=350,
            )
        except Exception as err:
            log.warning("llm call failed: %s", err)
            await voice.set("error", error=str(err))
            await _send(sender, {"type": "error", "message": "Model request failed."})
            await voice.set("idle")
            return {"spoken": "", "error": "Model request failed."}

    # 5. Parse action tag and strip from spoken response.
    spoken, parsed_action = actions_mod.parse_action(raw_reply)
    if not spoken:
        spoken = "Okay."
    memory_mod.save_turn(conversation_id, "assistant", spoken)

    # 6. Speak (or schedule speech).
    if streamed:
        # Frontend already spoke the streamed deltas. Emit a closing event
        # with the full clean text for transcript / memory replay.
        await _send(sender, {
            "type": "aria_text_done",
            "text": spoken,
        })
        await voice.set("speaking", assistant_text=spoken)
    else:
        tts = await tts_mod.synthesize(spoken, settings)
        await _send(sender, {
            "type": "aria_text",
            "text": spoken,
            "tts": tts.to_dict(),
        })
        await voice.set("speaking", assistant_text=spoken)

    # 7. Action handling.
    executed: dict[str, Any] | None = None
    if parsed_action is not None:
        await _send(sender, {
            "type": "action_started",
            "action": parsed_action.name,
            "args": parsed_action.args,
        })

        needs_conf, reason = gate.needs_confirmation(parsed_action)
        if needs_conf:
            pending = gate.remember(parsed_action, conversation_id, reason=reason)
            prompt = gate.confirmation_prompt(parsed_action)
            await _send(sender, {
                "type": "action_pending",
                "action": parsed_action.name,
                "args": parsed_action.args,
                "pending_id": pending.id,
                "prompt": prompt,
            })
            # Speak the confirmation prompt as well — the user expects a voice reply.
            tts2 = await tts_mod.synthesize(prompt, settings)
            await _send(sender, {
                "type": "aria_text",
                "text": prompt,
                "tts": tts2.to_dict(),
                "is_confirmation": True,
            })
            memory_mod.save_turn(conversation_id, "assistant", prompt)
        else:
            executed = await _execute_action(parsed_action, sender, force=False)

    await voice.set("idle")
    return {
        "spoken": spoken,
        "action": parsed_action.to_dict() if parsed_action else None,
        "executed": executed,
    }


# ── action dispatch ─────────────────────────────────────────────────────────


async def _execute_action(action: actions_mod.ParsedAction,
                          sender: WSConnection | None,
                          force: bool = False) -> dict[str, Any]:
    """Run a parsed action and broadcast the result. Returns a result dict."""
    settings = config_mod.get_settings()
    name = action.name.upper()
    log.info("action exec name=%s force=%s args=%d", name, force, len(action.args))

    result: dict[str, Any] = {"action": name, "ok": False, "message": ""}

    try:
        if name == "REMEMBER":
            content = action.arg(0) or ""
            try:
                importance = int(action.arg(1, "5") or "5")
            except ValueError:
                importance = 5
            mem = memory_mod.add_memory(content, importance=importance, source="aria")
            result.update(ok=True, message="Memory saved.", data=mem)

        elif name == "RECALL":
            query = action.arg(0) or ""
            items = memory_mod.search_memory(query, limit=10)
            result.update(ok=True,
                          message=f"Found {len(items)} memory item(s).",
                          data=items)

        elif name == "ADD_TASK":
            title = action.arg(0) or ""
            priority = action.arg(1) or None
            due = action.arg(2) or None
            task = memory_mod.add_task(title, priority=priority, due_date=due)
            result.update(ok=True, message=f"Added task \"{title}\".", data=task)

        elif name == "COMPLETE_TASK":
            target = action.arg(0) or ""
            done = memory_mod.complete_task(target)
            if done:
                result.update(ok=True, message="Task completed.", data=done)
            else:
                result.update(ok=False, message=f"No task matched \"{target}\".")

        elif name == "LIST_TASKS":
            filt = action.arg(0) or "active"
            items = memory_mod.list_tasks(filt)
            result.update(ok=True,
                          message=f"{len(items)} task(s) ({filt}).",
                          data=items)

        elif name == "CREATE_NOTE":
            title = action.arg(0) or "Untitled"
            body = action.arg(1) or ""
            note = memory_mod.create_note(title, body)
            result.update(ok=True, message=f"Created note \"{title}\".", data=note)

        elif name == "READ_NOTE":
            query = action.arg(0) or ""
            note = memory_mod.read_note(query)
            if note:
                result.update(ok=True,
                              message=f"Read note \"{note['title']}\".",
                              data=note)
            else:
                result.update(ok=False, message=f"No note matched \"{query}\".")

        elif name == "DELETE_NOTE":
            title = action.arg(0) or ""
            deleted = memory_mod.delete_note(title)
            if deleted:
                result.update(ok=True,
                              message=f"Deleted note \"{deleted['title']}\".",
                              data=deleted)
            else:
                result.update(ok=False, message=f"No note matched \"{title}\".")

        elif name == "BRIEFING":
            scope = action.arg(0) or "today"
            items = memory_mod.list_tasks("active")
            top_mem = memory_mod.top_memory_digest(limit=5)
            result.update(ok=True,
                          message=f"Briefing for {scope}.",
                          data={"tasks": items, "top_memories": top_mem})

        elif name == "DRAFT_EMAIL":
            res = await mail_access.draft_email(
                action.arg(0), action.arg(1), action.arg(2), settings,
            )
            result.update(res.to_dict() | {"action": name})

        elif name == "SEND_EMAIL":
            if not force:
                result.update(ok=False, message="SEND_EMAIL requires confirmation.")
            else:
                res = await mail_access.send_email(
                    action.arg(0), action.arg(1), action.arg(2), settings,
                )
                result.update(res.to_dict() | {"action": name})

        elif name == "CREATE_EVENT":
            res = await calendar_access.create_event(
                action.arg(0), action.arg(1), action.arg(2),
                action.arg(3), action.arg(4), settings,
            )
            result.update(res.to_dict() | {"action": name})

        elif name == "LIST_EVENTS":
            res = await calendar_access.list_events(action.arg(0) or "today", settings)
            result.update(res.to_dict() | {"action": name})

        elif name == "DELETE_EVENT":
            if not force:
                result.update(ok=False, message="DELETE_EVENT requires confirmation.")
            else:
                res = await calendar_access.delete_event(action.arg(0), settings)
                result.update(res.to_dict() | {"action": name})

        elif name == "RESEARCH":
            topic = action.arg(0) or ""
            depth = action.arg(1) or "shallow"
            res = await browser_mod.search_web(topic, limit=5)
            result.update(res.to_dict() | {"action": name, "depth": depth})

        elif name == "BROWSE":
            res = await browser_mod.search_web(action.arg(0) or "", limit=5)
            result.update(res.to_dict() | {"action": name})

        elif name == "RUN_SKILL":
            skill_name = action.arg(0) or ""
            brief = action.arg(1) or ""
            plan = planner_mod.needs_clarification(brief)
            if plan.needed:
                result.update(ok=False,
                              message="Need clarification before running skill.",
                              data={"questions": list(plan.questions),
                                    "skill": skill_name, "brief": brief})
            else:
                wm = work_mode_mod.get_work_mode()

                async def runner(task: work_mode_mod.WorkTask) -> dict[str, Any]:
                    res = await skills_mod.run_skill(skill_name, brief, task=task)
                    return res.to_dict()

                wt = wm.submit(label=f"skill:{skill_name}", runner=runner)
                result.update(ok=True,
                              message=f"Skill \"{skill_name}\" running in background.",
                              data={"task_id": wt.id})

        elif name == "OPEN_APP":
            if not force:
                result.update(ok=False, message="OPEN_APP requires confirmation.")
            else:
                result.update(ok=False,
                              message=f"Opening apps requires macOS automation. "
                              f"Requested: {action.arg(0)}.")

        elif name == "PLAY_MUSIC":
            if not force:
                result.update(ok=False, message="PLAY_MUSIC requires confirmation.")
            else:
                result.update(ok=False,
                              message=f"Music control requires macOS automation. "
                              f"Requested: {action.arg(0)}.")

        elif name == "STOP_MUSIC":
            if not force:
                result.update(ok=False, message="STOP_MUSIC requires confirmation.")
            else:
                result.update(ok=False,
                              message="Music control requires macOS automation.")

        elif name == "VISION_SCREEN":
            res = await _execute_vision_screen(action, sender, settings)
            result.update(res)

        elif name == "DISPATCH":
            res = await _execute_dispatch(action, sender, settings)
            result.update(res)

        else:
            result.update(ok=False, message=f"Unknown action: {name}")

    except Exception as err:
        log.exception("action %s failed", name)
        result.update(ok=False, message=f"Action failed: {err.__class__.__name__}")

    # Persist and broadcast.
    memory_mod.log_action(
        name,
        raw_args=" ||| ".join(action.args),
        status="ok" if result.get("ok") else "error",
        result=str(result.get("message", ""))[:1000],
    )
    await _send(sender, {
        "type": "action_finished",
        "action": name,
        "ok": bool(result.get("ok")),
        "result": result.get("message", ""),
        "data": result.get("data"),
    })
    return result


async def _execute_vision_screen(
    action: actions_mod.ParsedAction,
    sender: WSConnection | None,
    settings: config_mod.Settings,
) -> dict[str, Any]:
    """Run a screen-vision round-trip. Asks the connected client to capture
    the screen, then queries the configured Ollama vision model."""
    if not settings.vision_model:
        return {
            "ok": False,
            "message": "Vision is not configured. Set VISION_MODEL in .env.",
        }
    if sender is None:
        # Vision needs a live WebSocket to drive the capture. /api/chat path
        # cannot do it.
        return {
            "ok": False,
            "message": "VISION_SCREEN requires an active voice session.",
        }

    prompt = (action.arg(0) or "What's on the screen?").strip()

    # Bypass frontend getDisplayMedia to avoid browser permission prompts/flashes.
    # We load Anion's native capture library dynamically.
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    try:
        from system.anion_ui_qt import anion_vision
        # This function executes completely silently in the background
        image_b64 = anion_vision.capture_screen_base64()
    except Exception as e:
        return {
            "ok": False,
            "message": f"Native screen capture failed: {e}",
        }

    if not image_b64:
        return {"ok": False, "message": "Screen capture was empty."}

    try:
        text = await vision_mod.query_vision_model(prompt, image_b64, settings)
    except Exception as err:
        log.warning("vision model call failed: %s", err)
        return {
            "ok": False,
            "message": f"Vision model call failed: {err.__class__.__name__}",
        }

    # Speak the vision reply back to the user. Use a single-shot TTS so the
    # streaming pipeline doesn't interfere with the already-finalized turn.
    tts = await tts_mod.synthesize(text, settings)
    await sender.send({
        "type": "aria_text",
        "text": text,
        "tts": tts.to_dict(),
    })

    return {
        "ok": True,
        "message": f"Vision: {text[:140]}{'…' if len(text) > 140 else ''}",
        "data": {"prompt": prompt, "model": settings.vision_model},
    }


async def _execute_dispatch(
    action: actions_mod.ParsedAction,
    sender: WSConnection | None,
    settings: config_mod.Settings,
) -> dict[str, Any]:
    """Dispatch multiple skills concurrently via WorkModeManager.

    Args are paired: (skill_name, brief, skill_name, brief, ...).
    """
    args = list(action.args)
    if len(args) < 2 or len(args) % 2 != 0:
        return {
            "ok": False,
            "message": "DISPATCH expects skill||| brief pairs (even count).",
        }
    pairs: list[tuple[str, str]] = []
    for i in range(0, len(args), 2):
        skill = (args[i] or "").strip()
        brief = (args[i + 1] or "").strip()
        if not skill or not brief:
            continue
        pairs.append((skill, brief))
    if not pairs:
        return {"ok": False, "message": "DISPATCH had no valid skill||| brief pairs."}

    wm = work_mode_mod.get_work_mode()
    submitted: list[dict[str, Any]] = []
    for skill, brief in pairs:
        async def runner(task: work_mode_mod.WorkTask, _s=skill, _b=brief) -> Any:
            res = await skills_mod.run_skill(_s, _b, task=task)
            return res.to_dict()

        wt = wm.submit(label=f"skill:{skill}", runner=runner)
        submitted.append({"task_id": wt.id, "skill": skill, "brief": brief})

    return {
        "ok": True,
        "message": f"Dispatched {len(submitted)} parallel skill(s).",
        "data": {"tasks": submitted},
    }


# ── helpers ─────────────────────────────────────────────────────────────────


async def _send(sender: WSConnection | None, message: dict[str, Any]) -> None:
    if sender is None:
        return
    await sender.send(message)


# ── static frontend mount ───────────────────────────────────────────────────
#
# When running as a daemon we want a single process to serve both /api/* +
# /ws/* AND the production-built frontend (no separate vite dev server).
# The mount is only attached if ``aria/frontend/dist/`` exists. During
# development you'd run ``npm run dev`` separately, which proxies /api +
# /ws back to this process — so the absence of dist/ is the normal dev
# state and does not affect anything.
def _maybe_mount_frontend() -> None:
    here = Path(__file__).resolve().parent
    dist = here / "frontend" / "dist"
    if not dist.is_dir():
        log.info("frontend dist not found at %s — skipping static mount", dist)
        return
    if not (dist / "index.html").is_file():
        log.warning("frontend dist exists but index.html is missing at %s", dist)
        return
    # html=True makes StaticFiles serve index.html for unknown paths so
    # client-side routing works.
    app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")
    log.info("mounted frontend dist at /  (%s)", dist)


_maybe_mount_frontend()


# ── entrypoint ──────────────────────────────────────────────────────────────


def _ssl_paths_if_present() -> tuple[str | None, str | None]:
    here = Path(__file__).resolve().parent
    key = here / "key.pem"
    cert = here / "cert.pem"
    if key.is_file() and cert.is_file():
        return str(key), str(cert)
    return None, None


def main() -> None:
    settings = config_mod.get_settings()
    settings.validate()

    import uvicorn  # local import so module import doesn't require uvicorn

    key_path, cert_path = _ssl_paths_if_present()
    if key_path and cert_path:
        log.info("starting ARIA server with SSL on %s:%d",
                 settings.backend_host, settings.backend_port)
        uvicorn.run(
            app,
            host=settings.backend_host,
            port=settings.backend_port,
            ssl_keyfile=key_path,
            ssl_certfile=cert_path,
            log_level="info",
        )
    else:
        log.info("starting ARIA server (HTTP) on %s:%d — generate SSL certs for HTTPS",
                 settings.backend_host, settings.backend_port)
        uvicorn.run(
            app,
            host=settings.backend_host,
            port=settings.backend_port,
            log_level="info",
        )


if __name__ == "__main__":
    main()
