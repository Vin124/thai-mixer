"""
Smoke test for the live quiz (quiz.py) against a throwaway SQLite file, with
Google sign-in faked and the quiz's clock under the test's control. Run from
the repo root:

    .venv/Scripts/python tests/quiz_smoke.py      (Windows)
    .venv/bin/python tests/quiz_smoke.py          (macOS / Linux)

Prints one line per check and exits non-zero on the first failure.
"""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DB_FILE = os.path.join(tempfile.mkdtemp(), "quiz.db")
os.environ.update(DATABASE_URL="", SUPABASE_SERVICE_KEY="", SUPABASE_URL="https://proj.supabase.co",
                  SUPABASE_ANON_KEY="anon", ADMIN_EMAILS="boss@example.com", FLASK_SECRET_KEY="x")

import db  # noqa: E402
db.SQLITE_PATH = DB_FILE
import auth  # noqa: E402

USERS = {
    "a": {"id": "ua", "email": "a@example.com", "name": "Ann Host"},
    "b": {"id": "ub", "email": "b@example.com", "name": "Bo Guest"},
    "boss": {"id": "uboss", "email": "boss@example.com", "name": "Boss"},
}
auth.exchange = lambda code, verifier: dict(USERS[code])

import app as A  # noqa: E402
import quiz  # noqa: E402

CLOCK = [1_000_000]
quiz.now_ms = lambda: CLOCK[0]


def advance(ms):
    CLOCK[0] += ms


n = 0


def check(name, ok, detail=""):
    global n
    n += 1
    print(f"{'ok ' if ok else 'FAIL'} {n:2} {name}" + (f"  [{detail}]" if not ok and detail else ""))
    if not ok:
        sys.exit(1)


def client(who=None, next_path="/"):
    t = A.app.test_client()
    if who:
        t.get(f"/login/google?next={next_path}")
        assert t.get(f"/auth/callback?code={who}").status_code == 302
    return t


def joined(code, name):
    t = A.app.test_client()
    r = t.post(f"/q/{code}", data={"name": name})
    assert r.status_code == 302 and r.location.endswith(f"/q/{code}/play"), (r.status_code, r.location)
    return t


# --- creating ---
anon = A.app.test_client()
check("/quiz/new asks for sign-in", "/login/google" in anon.get("/quiz/new").location)
host = client("a")
check("new-quiz page lists the Thai pack", b"Thai Retreat Trivia" in host.get("/quiz/new").data)
check("homepage links to the quiz", b"/quiz/new" in host.get("/").data)
check("an odd time limit is refused",
      host.post("/quiz/new", data={"pack": "thai-retreat", "seconds": "7"}).status_code == 400)
r = host.post("/quiz/new", data={"pack": "thai-retreat", "seconds": "20"})
check("creating a quiz lands on its master screen", r.status_code == 302 and r.location.endswith("/host"),
      r.location)
code = r.location.split("/q/")[1].split("/")[0]
qz = quiz.by_code(code)
check("quiz copies all 20 questions with answers and 20 s limits",
      len(qz["pack"]["questions"]) == 20 and qz["pack"]["questions"][1]["answer"] == 2
      and all(q["seconds"] == 20 for q in qz["pack"]["questions"]) and qz["phase"] == "lobby")
check("master screen renders with the code and QR link",
      code.encode() in host.get(f"/q/{code}/host").data and b"/q/" + code.encode() in host.get(f"/q/{code}/host").data)
check("listed under 'Your quizzes'", code.encode() in host.get("/quiz/new").data)
check("someone else can't open the master screen", client("b").get(f"/q/{code}/host").status_code == 403)
check("signed-out visitor is sent to sign in for the master screen",
      "/login/google" in anon.get(f"/q/{code}/host").location)
check("superadmin can open any master screen", client("boss").get(f"/q/{code}/host").status_code == 200)
check("unknown quiz code is a 404", anon.get("/q/ZZZZZZ").status_code == 404)

# --- joining ---
check("homepage code box finds the quiz", anon.get(f"/join?code={code.lower()}").location.endswith(f"/q/{code}"))
check("join page renders without sign-in", anon.get(f"/q/{code}").status_code == 200)
check("blank nickname refused", anon.post(f"/q/{code}", data={"name": "  "}).status_code == 400)
p1 = joined(code, "Nok")
p2 = joined(code, "Arm")
p3 = joined(code, "Prim P.")
check("duplicate nickname refused (any case)", anon.post(f"/q/{code}", data={"name": "nok"}).status_code == 400)
check("a joined player's join link goes straight to play", p1.get(f"/q/{code}").location.endswith("/play"))
check("player page renders", b"Nok" in p1.get(f"/q/{code}/play").data)
check("state needs a player", anon.get(f"/q/{code}/api/state").status_code == 401)
s = p1.get(f"/q/{code}/api/state").json
check("player sees the lobby", s["phase"] == "lobby" and s["players"] == 3 and s["me"]["name"] == "Nok")
check("players can't read host state", p1.get(f"/q/{code}/api/state?as=host").status_code == 403)
hs = host.get(f"/q/{code}/api/state?as=host").json
check("host sees everyone in the lobby", [x["name"] for x in hs["names"]] == ["Nok", "Arm", "Prim P."])

# --- host controls ---
check("players can't drive the quiz",
      p1.post(f"/q/{code}/api/host", json={"action": "next", "key": "lobby:0"}).status_code == 403)
kick_me = joined(code, "Joke Name")
kid = next(x["id"] for x in host.get(f"/q/{code}/api/state?as=host").json["names"] if x["name"] == "Joke Name")
host.post(f"/q/{code}/api/host", json={"action": "kick", "player": kid})
check("kicked player is out and bounced to join", kick_me.get(f"/q/{code}/api/state").status_code == 401
      and quiz.by_code(code)["n_players"] == 3)
check("stale Next does nothing", host.post(f"/q/{code}/api/host",
                                           json={"action": "next", "key": "board:4"}).json["phase"] == "lobby")
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "lobby:0"}).json
check("Start opens question 1 with the read-in", s["phase"] == "question" and s["index"] == 0
      and s["opensIn"] == quiz.READ_MS and s["remaining"] == 20000)
check("double-clicked Start doesn't skip ahead", host.post(
    f"/q/{code}/api/host", json={"action": "next", "key": "lobby:0"}).json["key"] == "question:0")

# --- answering ---
ps = p1.get(f"/q/{code}/api/state").json
check("phone gets the question without the answer", ps["question"]["choices"][1] == "Elephant"
      and "answer" not in ps and ps["me"]["choice"] is None)
check("answers before they open are refused",
      p1.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 1}).status_code == 409)
advance(quiz.READ_MS)
check("bad choice refused", p1.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 4}).status_code == 400)
check("bool choice refused", p1.post(f"/q/{code}/api/answer", json={"index": 0, "choice": True}).status_code == 400)
check("wrong question index refused", p1.post(f"/q/{code}/api/answer", json={"index": 3, "choice": 1}).status_code == 409)
check("instant right answer accepted", p1.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 1}).status_code == 200)
check("second answer refused", p1.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 2}).status_code == 409)
check("phone shows its locked-in choice", p1.get(f"/q/{code}/api/state").json["me"]["choice"] == 1)
advance(10000)
p2.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 1})   # right, half-way
check("still open while someone hasn't answered", quiz.by_code(code)["phase"] == "question")
p3.post(f"/q/{code}/api/answer", json={"index": 0, "choice": 0})   # wrong
check("last answer closes the question", quiz.by_code(code)["phase"] == "reveal")
r1, r2, r3 = (p.get(f"/q/{code}/api/state").json for p in (p1, p2, p3))
check("instant right answer = 1000, half-time = 750, wrong = 0",
      (r1["me"]["answer"]["points"], r2["me"]["answer"]["points"], r3["me"]["answer"]["points"]) == (1000, 750, 0),
      (r1["me"], r2["me"], r3["me"]))
check("reveal shows the answer and the counts", r1["answer"] == 1 and r1["counts"] == [1, 2, 0, 0])
check("ranks and totals", (r1["me"]["rank"], r2["me"]["rank"], r3["me"]["rank"]) == (1, 2, 3)
      and r1["me"]["points"] == 1000)

# --- board, timeout, final ---
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "reveal:0"}).json
check("Next goes to the leaderboard", s["phase"] == "board" and [b["name"] for b in s["board"]] == ["Nok", "Arm", "Prim P."]
      and s["board"][0]["gained"] == 1000)
check("phone sees its rank on the board", p2.get(f"/q/{code}/api/state").json["me"]["rank"] == 2)
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "board:0"}).json
check("Next opens question 2", s["phase"] == "question" and s["index"] == 1)
advance(quiz.READ_MS + 5000)
p1.post(f"/q/{code}/api/answer", json={"index": 1, "choice": 2})
advance(15000 + quiz.GRACE_MS)
check("question closes by itself when time is up", p1.get(f"/q/{code}/api/state").json["phase"] == "reveal")
check("late answer refused", p2.post(f"/q/{code}/api/answer", json={"index": 1, "choice": 2}).status_code == 409)
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "reveal:1"}).json
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "board:1"}).json
check("Skip timer closes the question early", host.post(
    f"/q/{code}/api/host", json={"action": "next", "key": "question:2"}).json["phase"] == "reveal")
# Jump to the last question to test the end.
db.query("UPDATE mixer_quizzes SET phase = 'reveal', q_index = 19 WHERE code = ?", (code,))
s = host.post(f"/q/{code}/api/host", json={"action": "next", "key": "reveal:19"}).json
check("after the last question Next goes to the final podium", s["phase"] == "final" and s["board"][0]["name"] == "Nok")
fin = p3.get(f"/q/{code}/api/state").json
check("phone sees its final place", fin["phase"] == "final" and fin["me"]["rank"] == 3)
s = host.post(f"/q/{code}/api/host", json={"action": "restart"}).json
check("Play again keeps players, clears scores", s["phase"] == "lobby" and s["players"] == 3
      and not db.query("SELECT 1 FROM mixer_quiz_answers"))
check("unknown action refused", host.post(f"/q/{code}/api/host", json={"action": "boom"}).status_code == 400)
check("main app smoke pages still render", anon.get("/").status_code == 200)

print(f"\nAll {n} quiz checks passed.")
