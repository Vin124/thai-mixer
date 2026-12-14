"""
ai_sets.py — "Build with AI" for the set builder. The person answers a few
questions about their event; Claude drafts a whole set (bingo card,
challenges, performances, roles) and the editor opens prefilled with it, so
they review and change it before anything is saved.

The model is called in Anthropic Messages format with ANTHROPIC_API_KEY
(AI_MODEL picks the model, ANTHROPIC_BASE_URL points at a stand-in for
tests). Each run is logged to mixer_generation_requests / mixer_llm_responses
on Postgres, the same tables mixer-admin's /generations page shows.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

import db
import game

DEFAULT_MODEL = "claude-sonnet-5-5"
VIBES = ("Chill and friendly", "Wild and silly", "Wholesome", "Competitive", "Professional")
LANGUAGES = ("English", "Thai", "Chinese", "Japanese", "Korean", "Vietnamese", "Indonesian",
             "Filipino", "Hindi", "Spanish", "French", "German", "Portuguese", "Arabic")
FIELDS = {  # text answers: name -> max length. Languages are a separate tick-list.
    "occasion": 200, "guests": 200, "vibe": 40, "interests": 200, "avoid": 200,
}


class AIError(Exception):
    """Something the person should see, worded for them."""


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def model():
    return os.environ.get("AI_MODEL") or DEFAULT_MODEL


def prefs_from(form):
    """The questionnaire answers, trimmed. Raises AIError if the one
    required answer is missing."""
    p = {k: " ".join(str(form.get(k) or "").split())[:limit] for k, limit in FIELDS.items()}
    if p["vibe"] not in VIBES:
        p["vibe"] = VIBES[0]
    # Ticked boxes, in list order; unknown values dropped; none ticked means English.
    ticked = set(form.getlist("language")) if hasattr(form, "getlist") else set()
    p["languages"] = [lang for lang in LANGUAGES if lang in ticked] or [LANGUAGES[0]]
    if not p["occasion"]:
        raise AIError("Tell us what the event is, so the AI knows what to make.")
    return p


SYSTEM = """You write content packs for Mixer, a phone game people play at parties and
club events to meet each other. A pack has:
- a bingo card of 24 "find someone who..." squares (each a short trait someone in
  the room might have, e.g. "Has lived in 3+ countries") plus a free square;
- team-up challenges: things to do with people you just met, proven by a photo or video;
- performances: small brave moments in front of the room, proven by a photo or video;
- up to 4 roles guests pick when they join (e.g. "Host" / "Guest"), each with a short hint.

Rules:
- Fit the event, guests, vibe and interests you are given. Be specific to them, not generic.
- Everything must be safe, kind and inclusive. Never ask about religion, health,
  sexuality, money, politics, body size or anything that singles someone out.
  Respect anything the host asks you to avoid.
- Bingo squares are answerable by chatting, at most 80 characters, all different.
- Write in the requested language. If several are listed, the guests speak all of
  them: mix them across the pack the way a multilingual group would (some squares
  and activities in each, or a short line in one with the other alongside), so
  nobody is left out. Keep each string within its character limit.
- Reply with ONLY one JSON object, no prose and no code fences, in exactly this shape:
{"title": "set name, max 40 chars", "emoji": "one emoji", "description": "who it's for, max 140 chars",
 "event_name": "max 60 chars", "square_points": 1, "line_bonus": 5, "free_square": "max 60 chars",
 "bingo_traits": ["24 strings"],
 "challenges": [{"title": "max 100 chars", "detail": "max 200 chars", "points": 3, "proof": "photo"}],
 "performances": [{"title": "...", "detail": "...", "points": 5, "proof": "video"}],
 "roles": [{"label": "max 20 chars", "hint": "max 40 chars"}]}
proof is one of "photo", "video", "either". Give 5-7 challenges, 2-4 performances,
points between 1 and 10, and 2-4 roles."""


def prompt(p):
    lines = [f"Event: {p['occasion']}",
             f"Who's coming: {p['guests'] or 'not said'}",
             f"Vibe: {p['vibe']}",
             f"Languages: {', '.join(p['languages'])}",
             f"Interests or themes to use: {p['interests'] or 'not said'}",
             f"Avoid: {p['avoid'] or 'nothing extra'}"]
    return "Make a Mixer pack for this event.\n" + "\n".join(lines)


def call_model(system, user_text):
    """One Messages API call. Returns (text, input_tokens, output_tokens)."""
    base = (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")
    body = json.dumps({"model": model(), "max_tokens": 16000, "system": system,
                       "messages": [{"role": "user", "content": user_text}]}).encode()
    req = urllib.request.Request(base + "/v1/messages", data=body, method="POST", headers={
        "content-type": "application/json", "anthropic-version": "2023-06-01",
        "x-api-key": os.environ.get("ANTHROPIC_API_KEY", "")})
    try:
        with urllib.request.urlopen(req, timeout=170) as r:
            out = json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read()[:500].decode("utf-8", "replace")
        print(f"ai_sets: model call failed {e.code}: {detail}", file=sys.stderr)
        raise AIError("The AI couldn't make a set just now — try again in a minute.") from e
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"ai_sets: model call failed: {e}", file=sys.stderr)
        raise AIError("The AI took too long to answer — try again.") from e
    text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    usage = out.get("usage") or {}
    return text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)


def parse(text):
    """(meta, pack) from the model's reply. Raises AIError if it isn't a
    usable set; game.clean applies the same rules as a hand-made set."""
    start, end = text.find("{"), text.rfind("}")
    try:
        raw = json.loads(text[start:end + 1]) if start != -1 else None
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        raise AIError("The AI's answer came back garbled — try again.")
    traits = raw.get("bingo_traits")
    if isinstance(traits, list):
        raw["bingo_traits"] = [str(t)[:80] for t in traits][:24]  # extras are harmless; cut them
    for key in ("challenges", "performances"):
        items = raw.get(key) if isinstance(raw.get(key), list) else []
        raw[key] = [{**a, "title": str(a.get("title") or "")[:100],
                     "points": max(0, min(100, int(a["points"]))) if str(a.get("points", "")).isdigit() else 3,
                     "proof": a.get("proof") if a.get("proof") in game.PROOFS else "either"}
                    for a in items if isinstance(a, dict)]
    roles = raw.get("roles") if isinstance(raw.get("roles"), list) else []
    raw["roles"] = [{"label": str(r.get("label") or "")[:20], "hint": str(r.get("hint") or "")[:40]}
                    for r in roles if isinstance(r, dict)][:4]
    for key, limit in (("event_name", 60), ("free_square", 60)):
        raw[key] = str(raw.get(key) or "")[:limit]
    try:
        pack = game.clean(raw)
    except ValueError as e:
        raise AIError(f"The AI's draft didn't fit ({e}) — try again.") from e
    meta = {"title": str(raw.get("title") or pack["event_name"])[:40],
            "emoji": "".join(str(raw.get("emoji") or "").split())[:8],
            "description": " ".join(str(raw.get("description") or "").split())[:140],
            "public": False}
    return meta, pack


def _log(user_id, p, user_text, reply, tokens, ms, error, now):
    """Record the run for the admin app. A logging failure is reported but
    never costs the person their draft."""
    if not db.USE_PG:
        return
    try:
        req = db.query("""INSERT INTO mixer_generation_requests (user_id, input, status, error, created_at, finished_at)
                          VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
                       (user_id, json.dumps({"kind": "set", **p}, ensure_ascii=False),
                        "failed" if error else "done", error, now, now), one=True)
        m = db.query("SELECT id FROM mixer_llm_models WHERE model_id = ? LIMIT 1", (model(),), one=True)
        db.query("""INSERT INTO mixer_llm_responses (request_id, model_id, prompt, response,
                                                     input_tokens, output_tokens, latency_ms, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                 (req["id"], m["id"] if m else None, SYSTEM + "\n\n" + user_text, reply,
                  tokens[0], tokens[1], ms, now))
    except Exception as e:  # noqa: BLE001 — the draft matters more than the log
        print(f"ai_sets: couldn't log the run: {e!r}", file=sys.stderr)


def generate(p, user_id, now):
    """(meta, pack) drafted from the answers. Raises AIError."""
    if not available():
        raise AIError("AI set building isn't switched on for this site yet.")
    user_text = prompt(p)
    started = time.monotonic()
    reply, tokens = "", (0, 0)
    try:
        reply, *tokens = call_model(SYSTEM, user_text)
        result = parse(reply)
    except AIError as e:
        _log(user_id, p, user_text, reply, tokens, int((time.monotonic() - started) * 1000), str(e), now)
        raise
    _log(user_id, p, user_text, reply, tokens, int((time.monotonic() - started) * 1000), "", now)
    return result
