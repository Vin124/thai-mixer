"""
Smoke test for "Build with AI" on the set builder, against a throwaway SQLite
file with Google sign-in faked and a local stand-in for the Anthropic API
(ANTHROPIC_BASE_URL), so it needs no key and no network. Run from the repo root:

    .venv/Scripts/python tests/ai_sets_smoke.py      (Windows)
    .venv/bin/python tests/ai_sets_smoke.py          (macOS / Linux)

Prints one line per check and exits non-zero on the first failure.
"""

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
DB_FILE = os.path.join(tempfile.mkdtemp(), "ai_sets_smoke.db")
os.environ.update(DATABASE_URL="", SUPABASE_SERVICE_KEY="", SUPABASE_URL="https://proj.supabase.co",
                  SUPABASE_ANON_KEY="anon", ADMIN_EMAILS="boss@example.com", FLASK_SECRET_KEY="x")
os.environ.pop("ANTHROPIC_API_KEY", None)

import db  # noqa: E402
db.SQLITE_PATH = DB_FILE
import auth  # noqa: E402

auth.exchange = lambda code, verifier: {"id": "ua", "email": "a@example.com", "name": "Ann Maker"}

import app as A  # noqa: E402
import ai_sets  # noqa: E402
import sets  # noqa: E402

DRAFT = {
    "title": "Songkran Welcome Night", "emoji": "💦", "description": "For new Thai club members.",
    "event_name": "Thai Club Songkran Mixer", "square_points": 1, "line_bonus": 5,
    "free_square": "FREE — สวัสดีปีใหม่!",
    "bingo_traits": [f"Has tried street food dish #{i}" for i in range(26)],  # 2 too many
    "challenges": [{"title": "Water-gun pose with 3 new friends", "detail": "Dry guns only!",
                    "points": 4, "proof": "photo"},
                   {"title": "Teach someone a Thai phrase", "points": "7", "proof": "audio"}],
    "performances": [{"title": "Sing one line of a luk thung song", "detail": "", "points": 5,
                      "proof": "video"}],
    "roles": [{"label": "พี่", "hint": "been here a while"}, {"label": "น้อง", "hint": "new this year"}],
}
calls = []
reply = {"text": json.dumps(DRAFT, ensure_ascii=False), "status": 200}


class FakeAnthropic(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        calls.append({"path": self.path, "key": self.headers.get("x-api-key"), "body": body})
        out = json.dumps({"content": [{"type": "thinking", "thinking": "{ not this }"},
                                      {"type": "text", "text": "Here you go:\n" + reply["text"]}],
                          "usage": {"input_tokens": 900, "output_tokens": 1500}}).encode()
        self.send_response(reply["status"])
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), FakeAnthropic)
threading.Thread(target=server.serve_forever, daemon=True).start()

n = 0


def check(name, ok, detail=""):
    global n
    n += 1
    print(f"{'ok ' if ok else 'FAIL'} {n:2} {name}" + (f"  [{detail}]" if not ok and detail else ""))
    if not ok:
        sys.exit(1)


def client(signed_in=True):
    t = A.app.test_client()
    if signed_in:
        t.get("/login/google?next=/")
        assert t.get("/auth/callback?code=a").status_code == 302
    return t


ANSWERS = {"occasion": "Thai club Songkran welcome night", "guests": "40 students, half new",
           "vibe": "Wild and silly", "language": ["Thai", "Japanese", "English", "Klingon"],
           "interests": "street food, water fights", "avoid": "no drinking"}

anon, a = client(False), client()
check("signed-out draft asks for sign-in", "/login/google" in anon.post("/sets/ai", data=ANSWERS).location)

page = a.get("/sets/new")
check("without a key the panel says AI is off", page.status_code == 200
      and b"Build it with AI" in page.data and b"isn't switched on" in page.data
      and b'name="occasion"' not in page.data)
r = a.post("/sets/ai", data=ANSWERS)
check("without a key a draft request is refused politely", r.status_code == 400
      and b"switched on" in r.data and not calls)

os.environ.update(ANTHROPIC_API_KEY="test-key", ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}")
page = a.get("/sets/new")
check("with a key the questionnaire shows", b'name="occasion"' in page.data
      and b"Draft my set" in page.data and b"Wild and silly" in page.data)
check("/sets links to the AI builder", b"Build a set with AI" in a.get("/sets").data)

r = a.post("/sets/ai", data={**ANSWERS, "occasion": "  "})
check("an empty event answer is refused before calling the model",
      r.status_code == 400 and b"Tell us what the event is" in r.data and not calls)

r = a.post("/sets/ai", data=ANSWERS)
call = calls[-1] if calls else {}
check("the model is called once with the key and the answers", len(calls) == 1
      and call["path"] == "/v1/messages" and call["key"] == "test-key"
      and "Songkran welcome night" in call["body"]["messages"][0]["content"]
      and "no drinking" in call["body"]["messages"][0]["content"]
      and "Languages: English, Thai, Japanese\n" in call["body"]["messages"][0]["content"]
      and "temperature" not in call["body"], call)
html = r.data.decode()
check("the editor opens prefilled with the draft", r.status_code == 200
      and 'value="Songkran Welcome Night"' in html and "Has tried street food dish #23" in html
      and "Water-gun pose with 3 new friends" in html and "luk thung" in html
      and "The AI drafted this set" in html, r.status_code)
check("extra squares are cut to 24 and the thinking block is ignored",
      "dish #24" not in html and "{ not this }" not in html)
check("bad proof becomes photo-or-video, string points are kept",
      'value="7"' in html and html.count('<option value="either" selected') >= 1)
check("answers stay filled in so you can redraft", 'value="40 students, half new"' in html
      and all(f'value="{v}" checked' in html for v in ("English", "Thai", "Japanese"))
      and 'value="Korean" checked' not in html and "Klingon" not in html)
check("nothing is saved until Create set", sets.library("ua") == sets.builtin_cards())

pack = ai_sets.parse(reply["text"])[1]
r = a.post("/sets/new", data={"title": "Songkran Welcome Night", "emoji": "💦",
                              "description": "x", "data": json.dumps(pack)})
mine = [s for s in sets.library("ua") if s["mine"]]
check("the reviewed draft saves as a normal set", r.status_code == 302 and len(mine) == 1
      and sets.get_own(mine[0]["id"], "ua")["pack"]["roles"][0]["label"] == "พี่")

a.post("/sets/ai", data={k: v for k, v in ANSWERS.items() if k != "language"})
check("no language ticked means English", "Languages: English\n" in calls[-1]["body"]["messages"][0]["content"])
check("the form lists more than Thai and English, as tick boxes",
      all(f'type="checkbox" name="language" value="{v}"' in a.get("/sets/new").data.decode()
          for v in ("Chinese", "Korean", "Spanish", "Hindi")))

reply["text"] = "Sorry, I can't help with that."
r = a.post("/sets/ai", data=ANSWERS)
check("a non-JSON answer shows a retry message and keeps the answers", r.status_code == 400
      and b"garbled" in r.data and b'value="40 students, half new"' in r.data)

reply["text"] = json.dumps({**DRAFT, "bingo_traits": ["only one"]})
r = a.post("/sets/ai", data=ANSWERS)
check("a draft that breaks the set rules is refused", r.status_code == 400
      and b"exactly 24 squares" in r.data)

reply.update(text="{}", status=529)
r = a.post("/sets/ai", data=ANSWERS)
check("an API error becomes a friendly message", r.status_code == 400 and b"try again in a minute" in r.data)

server.shutdown()
print(f"\nall {n} checks passed")
