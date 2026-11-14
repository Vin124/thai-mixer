// quiz_play.js — a player's phone in a live quiz (quiz.py). Polls the quiz
// state about once a second. The server's clock decides what counts; this
// page only animates the countdown between polls.
(() => {
  const C = window.QUIZ;
  const LETTERS = ["A", "B", "C", "D"];
  const $ = (id) => document.getElementById(id);
  let S = null;          // last state from the server
  let opensAt = 0;       // performance.now() when the answers open
  let endsAt = 0;        // performance.now() when time runs out
  let builtFor = "";     // question key the answer buttons were built for
  let current = "";      // view on screen
  let sending = false;
  let pollTimer = null;

  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const ordinal = (n) => {
    const s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  };
  const medal = (rank) => ({ 1: "🥇", 2: "🥈", 3: "🥉" })[rank] || "";

  function show(id) {
    if (current === id) return;
    current = id;
    document.querySelectorAll(".pview").forEach((v) => { v.hidden = v.id !== id; });
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 3500);
  }

  function locked(head, pick, choiceIndex, sub) {
    $("p-locked-head").textContent = head;
    const p = $("p-pick");
    p.textContent = pick;
    p.hidden = !pick;
    p.className = choiceIndex == null ? "ppick" : `ppick a${choiceIndex}`;
    $("p-locked-sub").textContent = sub;
    show("p-locked");
  }

  function result(verdict, cls, head, detail, rankLine) {
    const v = $("p-verdict");
    v.textContent = verdict;
    v.className = `pverdict ${cls}`;
    $("p-head").textContent = head;
    $("p-detail").textContent = detail;
    $("p-rank").textContent = rankLine || "";
    show("p-result");
  }

  async function poll() {
    clearTimeout(pollTimer);
    try {
      const r = await fetch(C.state, { cache: "no-store" });
      if (r.status === 401) { location.href = C.join; return; }  // never joined, or removed
      if (r.ok) render(await r.json());
    } catch (_) { /* a blip in the Wi-Fi: the next poll catches up */ }
    const fast = S && (S.phase === "question" || S.phase === "reveal");
    pollTimer = setTimeout(poll, fast ? 1000 : 2000);
  }

  function render(s) {
    if (sending) return;  // the answer request's own response decides the view
    S = s;
    const me = s.me || {};
    $("me-score").textContent = me.points != null ? `${fmt(me.points)} pts` : "";

    if (s.phase === "lobby") {
      show("p-wait");
      return;
    }

    if (s.phase === "question") {
      const now = performance.now();
      opensAt = now + s.opensIn;
      endsAt = opensAt + s.remaining;
      const num = `Question ${s.index + 1} of ${s.total}`;
      $("p-num").textContent = num;
      $("p-num2").textContent = num;
      $("p-text").textContent = s.question.text;
      $("p-text2").textContent = s.question.text;
      if (me.choice != null) {
        locked("Locked in", `${LETTERS[me.choice]} · ${s.question.choices[me.choice]}`,
               me.choice, "Waiting for everyone else…");
        return;
      }
      if (builtFor !== s.key) buildButtons(s);
      tick();
      return;
    }

    const rankLine = me.rank ? `${ordinal(me.rank)} of ${s.players} · ${fmt(me.points)} points` : "";
    if (s.phase === "reveal") {
      const a = me.answer;
      const right = `${LETTERS[s.answer]} · ${s.question.choices[s.answer]}`;
      if (a && a.correct) result("✓", "ok", "Correct!", `+${fmt(a.points)} points`, rankLine);
      else if (a) result("✗", "no", "Not this time", `The answer was ${right}`, rankLine);
      else result("⏱", "none", "Time's up", `The answer was ${right}`, rankLine);
    } else if (s.phase === "board") {
      result(medal(me.rank) || `#${me.rank}`, "rank", `You're ${ordinal(me.rank)}`,
             `${fmt(me.points)} points · next question coming up`);
    } else if (s.phase === "final") {
      result(medal(me.rank) || "🎉", "rank", `You finished ${ordinal(me.rank)} of ${s.players}`,
             `${fmt(me.points)} points. Thanks for playing!`);
    }
  }

  function buildButtons(s) {
    builtFor = s.key;
    $("p-buttons").replaceChildren(...s.question.choices.map((text, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `pans a${i}`;
      const letter = document.createElement("span");
      letter.className = "plet";
      letter.textContent = LETTERS[i];
      const label = document.createElement("span");
      label.textContent = text;
      b.append(letter, label);
      b.addEventListener("click", () => answer(i));
      return b;
    }));
  }

  async function answer(i) {
    if (sending || !S || S.phase !== "question" || performance.now() < opensAt) return;
    sending = true;
    const { index, question } = S;
    const pick = `${LETTERS[i]} · ${question.choices[i]}`;
    locked("Sending…", pick, i, "");
    try {
      const r = await fetch(C.answer, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ index, choice: i }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.status === 401) { location.href = C.join; return; }
      if (r.ok || /already answered/i.test(d.error || "")) {
        S.me.choice = i;  // so the countdown doesn't bring the buttons back before the next poll
        locked("Locked in", pick, i, "Waiting for everyone else…");
      } else {
        toast(d.error || "That didn't go through. Tap again.");
        current = "";
      }
    } catch (_) {
      toast("No connection. Tap your answer again.");
      current = "";
    } finally {
      sending = false;
      poll();
    }
  }

  // Runs every frame: the read-the-question countdown, then the answer bar.
  function tick() {
    if (S && S.phase === "question" && S.me.choice == null && !sending) {
      const now = performance.now();
      if (now < opensAt) {
        $("p-opens").textContent = Math.ceil((opensAt - now) / 1000);
        show("p-read");
      } else if (now < endsAt) {
        const frac = Math.max(0, (endsAt - now) / (S.question.seconds * 1000));
        $("p-bar").style.transform = `scaleX(${frac})`;
        show("p-answer");
      } else {
        locked("Time's up", "", null, "Let's see the answer…");
      }
    }
  }
  (function frame() { tick(); requestAnimationFrame(frame); })();

  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  poll();
})();
