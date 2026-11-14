"""
quiz.py — the live quiz. The host puts the master screen on the projector;
players scan its QR code (or type its code on the homepage), pick a nickname
and answer on their phones. A right answer scores 500-1000 points: the faster,
the more.

Pages and APIs (blueprint "quiz"):
  /quiz/new             create a quiz from a question pack (signed in)
  /q/<code>             join: what the QR points at; pick a nickname
  /q/<code>/play        the player's phone
  /q/<code>/host        master screen for the projector, with the host's controls
  /q/<code>/api/state   polled about once a second by the phones and the master screen
  /q/<code>/api/answer  a player's answer
  /q/<code>/api/host    host controls: next, kick, restart

A quiz moves lobby -> question -> reveal -> board -> question -> ... -> final.
In "question" everyone first gets READ_MS to read it, then the answers open
for the time limit. question -> reveal happens by itself once the time is up
or everyone has answered (settle(), run on every request, so serverless hosts
need no background job). Every other step is the host's Next button.

Players only type a nickname (no Google sign-in), so a whole room can join in
a minute; their browser session remembers which player they are. Only the
host signs in. app.py plugs this in with quiz.register(app, ...).
"""

import json
import secrets
import time
import uuid
from datetime import datetime, timezone

from flask import (Blueprint, abort, current_app, g, jsonify, redirect, render_template,
                   request, session, url_for)

import db
import game
import quiz_packs

READ_MS = 3000          # time to read the question before the answers open
GRACE_MS = 600          # answers still in flight when the clock hits zero count
DEFAULT_SECONDS = 20
SECONDS_CHOICES = (10, 15, 20, 30)
MAX_POINTS = 1000       # an instant right answer; the slowest right answer gets half
BOARD_SIZE = 5          # rows on the projector's between-questions leaderboard
FINAL_SIZE = 9          # podium + two columns of three on the final screen
NAME_MAX = 24

bp = Blueprint("quiz", __name__)
_hooks = {}


def register(app, current_user, is_superadmin, login_redirect, now):
    """Plug the quiz into the Mixer app. It borrows the app's sign-in helpers."""
    _hooks.update(current_user=current_user, is_superadmin=is_superadmin,
                  login_redirect=login_redirect, now=now)
    init_db()
    app.register_blueprint(bp)


def now_ms():
    return int(time.time() * 1000)


def init_db():
    """Create the quiz tables if missing. Safe to run on every start."""
    # One row per quiz: its own join code, a copy of its questions (JSON), and
    # where it is: phase, which question, and when that phase began (ms).
    db.query("""
        CREATE TABLE IF NOT EXISTS mixer_quizzes (
            id TEXT PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            host_id TEXT REFERENCES mixer_users(id) ON DELETE SET NULL,
            pack_id TEXT,
            data TEXT NOT NULL,
            phase TEXT NOT NULL DEFAULT 'lobby',
            q_index INTEGER NOT NULL DEFAULT 0,
            phase_at BIGINT NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )""")
    db.query("""
        CREATE TABLE IF NOT EXISTS mixer_quiz_players (
            id TEXT PRIMARY KEY,
            quiz_id TEXT NOT NULL REFERENCES mixer_quizzes(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (quiz_id, name_key)
        )""")
    # One answer per player per question; points are fixed when it arrives.
    db.query("""
        CREATE TABLE IF NOT EXISTS mixer_quiz_answers (
            player_id TEXT NOT NULL REFERENCES mixer_quiz_players(id) ON DELETE CASCADE,
            quiz_id TEXT NOT NULL,
            q_index INTEGER NOT NULL,
            choice INTEGER NOT NULL,
            correct INTEGER NOT NULL,
            points INTEGER NOT NULL,
            ms INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (player_id, q_index)
        )""")
    db.query("CREATE INDEX IF NOT EXISTS mixer_quiz_answers_q ON mixer_quiz_answers (quiz_id, q_index)")
    if db.USE_PG:
        # Same as db.init_db: no policies, so Supabase's public REST API can't
        # read these; the app connects as the owner, which RLS doesn't apply to.
        for table in ("mixer_quizzes", "mixer_quiz_players", "mixer_quiz_answers"):
            db.query(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


# ---------- quiz rows ----------

def by_code(code):
    """The quiz with this join code (with its questions parsed, and how many
    players and answers to the current question it has), or None."""
    code = (code or "").strip().upper()
    if not game.CODE_RE.fullmatch(code):
        return None
    row = db.query("""
        SELECT q.*,
               (SELECT COUNT(*) FROM mixer_quiz_players p WHERE p.quiz_id = q.id) AS n_players,
               (SELECT COUNT(*) FROM mixer_quiz_answers a
                 WHERE a.quiz_id = q.id AND a.q_index = q.q_index) AS n_answered
        FROM mixer_quizzes q WHERE q.code = ?""", (code,), one=True)
    if row:
        row["pack"] = json.loads(row["data"])
        row["n_players"], row["n_answered"] = int(row["n_players"]), int(row["n_answered"])
    return row


def clean(pack, seconds):
    """The questions a quiz keeps: four choices each, a valid answer, a time limit."""
    questions = []
    for i, item in enumerate(pack.get("questions") or []):
        text = " ".join(str(item.get("q", "")).split())[:240]
        choices = [" ".join(str(c).split())[:80] for c in item.get("choices") or []]
        answer = item.get("answer")
        if not text or len(choices) != 4 or not all(choices) or answer not in (0, 1, 2, 3):
            raise ValueError(f"Question {i + 1} needs text, four choices and a right answer.")
        questions.append({"q": text, "choices": choices, "answer": int(answer),
                          "seconds": int(item.get("seconds") or seconds)})
    if not questions:
        raise ValueError("A quiz needs at least one question.")
    return {"questions": questions}


def create(title, host_id, pack, seconds):
    """A new quiz in the lobby. Its code is unique across games and quizzes,
    so the homepage's "Got a code?" box can find either."""
    data = json.dumps(clean(pack, seconds), ensure_ascii=False)
    for _ in range(20):
        code = "".join(secrets.choice(game.CODE_ALPHABET) for _ in range(6))
        if not (db.query("SELECT 1 FROM mixer_quizzes WHERE code = ?", (code,), one=True)
                or game.by_code(code)):
            break
    else:
        raise RuntimeError("Couldn't find a free quiz code.")
    db.query("""INSERT INTO mixer_quizzes (id, code, title, host_id, pack_id, data, phase,
                                           q_index, phase_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'lobby', 0, 0, ?)""",
             (str(uuid.uuid4()), code, title, host_id, pack.get("id"), data, _hooks["now"]()))
    return by_code(code)


def question(quiz):
    return quiz["pack"]["questions"][quiz["q_index"]]


def limit_ms(q):
    return q["seconds"] * 1000


def move(quiz, phase, q_index):
    """Go to a new phase, but only from the one this request saw. Two clicks,
    or a poll and an answer settling the same question, change it once."""
    db.query("""UPDATE mixer_quizzes SET phase = ?, q_index = ?, phase_at = ?
                WHERE id = ? AND phase = ? AND q_index = ?""",
             (phase, q_index, now_ms(), quiz["id"], quiz["phase"], quiz["q_index"]))


def settle(quiz):
    """Close the question once its time is up or everyone has answered."""
    if quiz["phase"] != "question":
        return quiz
    deadline = quiz["phase_at"] + READ_MS + limit_ms(question(quiz)) + GRACE_MS
    everyone = 0 < quiz["n_players"] <= quiz["n_answered"]
    if now_ms() >= deadline or everyone:
        move(quiz, "reveal", quiz["q_index"])
        return by_code(quiz["code"])
    return quiz


def standings(quiz):
    """Every player with total points, points from the current question, and
    rank (ties share a rank), best first."""
    rows = db.query("""
        SELECT p.id, p.name,
               COALESCE(SUM(a.points), 0) AS points,
               COALESCE(SUM(CASE WHEN a.q_index = ? THEN a.points ELSE 0 END), 0) AS gained
        FROM mixer_quiz_players p LEFT JOIN mixer_quiz_answers a ON a.player_id = p.id
        WHERE p.quiz_id = ? GROUP BY p.id, p.name""", (quiz["q_index"], quiz["id"]))
    board = sorted(({"id": r["id"], "name": r["name"], "points": int(r["points"]),
                     "gained": int(r["gained"])} for r in rows),
                   key=lambda b: (-b["points"], b["name"].lower()))
    for i, b in enumerate(board):
        b["rank"] = board[i - 1]["rank"] if i and board[i - 1]["points"] == b["points"] else i + 1
    return board


# ---------- who's asking ----------

@bp.url_value_preprocessor
def load_quiz(endpoint, values):
    if values is not None and "code" in values:
        row = by_code(values.pop("code"))
        if not row:
            abort(404)
        g.quiz = settle(row)


@bp.url_defaults
def add_code(endpoint, values):
    if ("code" not in values and "quiz" in g
            and current_app.url_map.is_endpoint_expecting(endpoint, "code")):
        values["code"] = g.quiz["code"]


def current_user():
    return _hooks["current_user"]()


def is_host():
    user = current_user()
    return bool(user and (g.quiz["host_id"] == user["id"] or _hooks["is_superadmin"]()))


def current_player():
    """This browser's player in the loaded quiz, or None (never joined, or kicked)."""
    if "quiz_player" not in g:
        pid = (session.get("quiz_players") or {}).get(g.quiz["code"])
        g.quiz_player = db.query("SELECT * FROM mixer_quiz_players WHERE id = ? AND quiz_id = ?",
                                 (pid, g.quiz["id"]), one=True) if pid else None
    return g.quiz_player


def remember_player(player_id):
    players = dict(session.get("quiz_players") or {})
    players.pop(g.quiz["code"], None)
    players[g.quiz["code"]] = player_id
    session["quiz_players"] = dict(list(players.items())[-10:])  # keep the cookie small
    session.permanent = True


# ---------- pages ----------

@bp.route("/quiz/new", methods=["GET", "POST"])
def new():
    user = current_user()
    if not user:
        return _hooks["login_redirect"]()
    chosen = request.values.get("pack") or quiz_packs.PACKS[0]["id"]
    seconds = request.values.get("seconds", type=int, default=DEFAULT_SECONDS)
    title = " ".join(request.form.get("title", "").split())[:60]
    error = None
    if request.method == "POST":
        pack = quiz_packs.BY_ID.get(chosen)
        if not pack:
            error = "Pick a question pack."
        elif seconds not in SECONDS_CHOICES:
            error = "Pick a time per question."
        else:
            try:
                row = create(title or pack["title"], user["id"], pack, seconds)
            except ValueError as e:
                error = str(e)
            else:
                return redirect(url_for(".host", code=row["code"]))
    mine = db.query("""
        SELECT q.code, q.title, q.phase,
               (SELECT COUNT(*) FROM mixer_quiz_players p WHERE p.quiz_id = q.id) AS players
        FROM mixer_quizzes q WHERE q.host_id = ? ORDER BY q.created_at DESC LIMIT 20""",
                    (user["id"],))
    return render_template("quiz_new.html", packs=quiz_packs.PACKS, chosen=chosen,
                           seconds=seconds, seconds_choices=SECONDS_CHOICES, title=title,
                           error=error, mine=mine), (400 if error else 200)


@bp.route("/q/<code>", methods=["GET", "POST"])
def join():
    """Where the QR lands: pick a nickname and you're in."""
    if current_player():
        return redirect(url_for(".play"))
    user = current_user()
    error, name = None, (user["name"].split() or [""])[0] if user else ""
    if request.method == "POST":
        name = " ".join(request.form.get("name", "").split())[:NAME_MAX]
        taken = f"Someone here is already “{name}”. Add an initial or pick another name."
        if not name:
            error = "Type a nickname so everyone can see who's winning."
        elif db.query("SELECT 1 FROM mixer_quiz_players WHERE quiz_id = ? AND name_key = ?",
                      (g.quiz["id"], name.lower()), one=True):
            error = taken
        else:
            pid = str(uuid.uuid4())
            try:
                # Milliseconds, so the lobby lists people in the order they joined.
                joined_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                db.query("""INSERT INTO mixer_quiz_players (id, quiz_id, name, name_key, created_at)
                            VALUES (?, ?, ?, ?, ?)""",
                         (pid, g.quiz["id"], name, name.lower(), joined_at))
            except db.IntegrityError:  # the same name was taken a moment ago
                error = taken
            else:
                remember_player(pid)
                return redirect(url_for(".play"))
    return render_template("quiz_join.html", quiz=g.quiz, code=g.quiz["code"], error=error,
                           name=name, name_max=NAME_MAX), (400 if error else 200)


@bp.route("/q/<code>/play")
def play():
    player = current_player()
    if not player:
        return redirect(url_for(".join"))
    return render_template("quiz_play.html", quiz=g.quiz, code=g.quiz["code"], player=player)


@bp.route("/q/<code>/host")
def host():
    if not current_user():
        return _hooks["login_redirect"]()
    if not is_host():
        abort(403)
    return render_template("quiz_host.html", quiz=g.quiz, code=g.quiz["code"],
                           join_url=url_for(".join", _external=True))


# ---------- APIs ----------

def state(viewer):
    """What the phone (viewer="player") or the master screen ("host") shows
    now. The right answer is only included once the question has closed."""
    quiz = g.quiz
    phase, qi = quiz["phase"], quiz["q_index"]
    out = {"phase": phase, "index": qi, "total": len(quiz["pack"]["questions"]),
           "title": quiz["title"], "players": quiz["n_players"], "answered": quiz["n_answered"],
           "key": f"{phase}:{qi}"}
    if phase in ("question", "reveal"):
        q = question(quiz)
        out["question"] = {"text": q["q"], "choices": q["choices"], "seconds": q["seconds"]}
        if phase == "question":
            opens, t = quiz["phase_at"] + READ_MS, now_ms()
            out["opensIn"] = max(0, opens - t)
            out["remaining"] = max(0, min(limit_ms(q), opens + limit_ms(q) - t))
        else:
            out["answer"] = q["answer"]
            counts = [0, 0, 0, 0]
            for r in db.query("""SELECT choice, COUNT(*) AS n FROM mixer_quiz_answers
                                 WHERE quiz_id = ? AND q_index = ? GROUP BY choice""",
                              (quiz["id"], qi)):
                counts[r["choice"]] = int(r["n"])
            out["counts"] = counts

    if viewer == "host":
        if phase == "lobby":
            out["names"] = db.query("""SELECT id, name FROM mixer_quiz_players WHERE quiz_id = ?
                                       ORDER BY created_at, name""", (quiz["id"],))
        elif phase in ("board", "final"):
            size = BOARD_SIZE if phase == "board" else FINAL_SIZE
            out["board"] = [{k: b[k] for k in ("id", "name", "points", "gained", "rank")}
                            for b in standings(quiz)[:size]]
        return out

    player = current_player()
    me = {"name": player["name"]}
    if phase == "question":
        mine = db.query("SELECT choice FROM mixer_quiz_answers WHERE player_id = ? AND q_index = ?",
                        (player["id"], qi), one=True)
        me["choice"] = mine["choice"] if mine else None
    elif phase in ("reveal", "board", "final"):
        mine = next(b for b in standings(quiz) if b["id"] == player["id"])
        me.update(points=mine["points"], rank=mine["rank"], gained=mine["gained"])
        if phase == "reveal":
            ans = db.query("""SELECT choice, correct, points FROM mixer_quiz_answers
                              WHERE player_id = ? AND q_index = ?""", (player["id"], qi), one=True)
            me["answer"] = ({"choice": ans["choice"], "correct": bool(ans["correct"]),
                             "points": ans["points"]} if ans else None)
    out["me"] = me
    return out


@bp.route("/q/<code>/api/state")
def api_state():
    if request.args.get("as") == "host":
        if not is_host():
            return jsonify(error="Only the host can see this."), 403
        return jsonify(state("host"))
    if not current_player():
        return jsonify(error="not_joined"), 401
    return jsonify(state("player"))


@bp.post("/q/<code>/api/answer")
def api_answer():
    player = current_player()
    if not player:
        return jsonify(error="not_joined"), 401
    quiz, data = g.quiz, request.get_json(silent=True) or {}
    index, choice = data.get("index"), data.get("choice")
    if type(choice) is not int or not 0 <= choice <= 3 or type(index) is not int:
        return jsonify(error="Pick one of the four answers."), 400
    if quiz["phase"] != "question" or index != quiz["q_index"]:
        return jsonify(error="Too late. That question has closed."), 409
    q = question(quiz)
    elapsed = now_ms() - (quiz["phase_at"] + READ_MS)
    if elapsed < 0:
        return jsonify(error="Hold on, the answers aren't open yet."), 409
    if elapsed > limit_ms(q) + GRACE_MS:
        return jsonify(error="Too late. Time's up."), 409
    correct = choice == q["answer"]
    points = round(MAX_POINTS * (1 - min(elapsed, limit_ms(q)) / limit_ms(q) / 2)) if correct else 0
    try:
        db.query("""INSERT INTO mixer_quiz_answers (player_id, quiz_id, q_index, choice, correct,
                                                    points, ms, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                 (player["id"], quiz["id"], index, choice, int(correct), points, elapsed,
                  _hooks["now"]()))
    except db.IntegrityError:
        return jsonify(error="You've already answered this one."), 409
    # The last answer in closes the question for everyone.
    settle(by_code(quiz["code"]))
    return jsonify(ok=True, choice=choice)


@bp.post("/q/<code>/api/host")
def api_host():
    if not is_host():
        return jsonify(error="Only the host can do that."), 403
    quiz, data = g.quiz, request.get_json(silent=True) or {}
    action = data.get("action")
    if action == "next":
        # Only act on the step the host was looking at, so a double-click
        # (or Space held down) can't skip a question.
        if data.get("key") == f"{quiz['phase']}:{quiz['q_index']}":
            qi, last = quiz["q_index"], quiz["q_index"] >= len(quiz["pack"]["questions"]) - 1
            step = {"lobby": ("question", 0),
                    "question": ("reveal", qi),        # end the timer early
                    "reveal": ("final", qi) if last else ("board", qi),
                    "board": ("question", qi + 1)}.get(quiz["phase"])
            if step:
                move(quiz, *step)
    elif action == "kick":
        db.query("DELETE FROM mixer_quiz_players WHERE id = ? AND quiz_id = ?",
                 (str(data.get("player", "")), quiz["id"]))
    elif action == "restart":
        db.query("DELETE FROM mixer_quiz_answers WHERE quiz_id = ?", (quiz["id"],))
        db.query("UPDATE mixer_quizzes SET phase = 'lobby', q_index = 0, phase_at = ? WHERE id = ?",
                 (now_ms(), quiz["id"]))
    else:
        return jsonify(error="Unknown action."), 400
    g.quiz = by_code(quiz["code"])
    return jsonify(state("host"))
