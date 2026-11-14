// quiz_host.js — the master screen of a live quiz (quiz.py): lobby with the
// QR code, questions with a countdown, the answer reveal, the leaderboard and
// the podium, plus the host's buttons. Polls about once a second; the server
// closes each question when time is up or everyone has answered.
(() => {
  const C = window.QUIZ;
  const LETTERS = ["A", "B", "C", "D"];
  const $ = (id) => document.getElementById(id);
  let S = null;
  let opensAt = 0, endsAt = 0;
  let tilesFor = "";      // question text the answer tiles were built for
  let lobbyIds = "";      // player ids the lobby list was built from
  const seen = new Set(); // players already shown, so only newcomers pop in
  let boardFor = "";      // state key the leaderboard / podium was built for
  let busy = false;
  let pollTimer = null;

  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  // People who can't scan type the site's address and the code (homepage "Got a code?" box).
  document.querySelectorAll(".hurl").forEach((e) => { e.textContent = new URL(C.join).host; });
  new QRCode($("qr-big"), { text: C.join, width: 720, height: 720, correctLevel: QRCode.CorrectLevel.M });
  new QRCode($("qr-mini"), { text: C.join, width: 240, height: 240, correctLevel: QRCode.CorrectLevel.M });

  function view(id) {
    document.querySelectorAll(".hview").forEach((v) => { v.hidden = v.id !== id; });
  }

  function toast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 4000);
  }

  async function poll() {
    clearTimeout(pollTimer);
    try {
      const r = await fetch(C.state, { cache: "no-store" });
      if (r.ok) render(await r.json());
      else if (r.status === 403) toast("You're not the host of this quiz. Sign in with the host's account.");
    } catch (_) { /* network blip: try again next tick */ }
    const fast = S && (S.phase === "question" || S.phase === "reveal" || S.phase === "lobby");
    pollTimer = setTimeout(poll, fast ? 1000 : 2000);
  }

  async function act(body) {
    if (busy) return;
    busy = true;
    try {
      const r = await fetch(C.host, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok) render(d);
      else toast(d.error || "That didn't work. Try again.");
    } catch (_) {
      toast("No connection. Try again.");
    } finally {
      busy = false;
    }
  }

  function render(s) {
    S = s;
    $("mini").hidden = s.phase === "lobby";
    const last = s.index + 1 >= s.total;
    const next = $("next");
    next.textContent = { lobby: "Start", question: "Skip timer", reveal: last ? "Final results" : "Next",
                         board: "Next question" }[s.phase] || "Next";
    next.hidden = s.phase === "final";
    next.disabled = s.phase === "lobby" && s.players === 0;
    $("restart").hidden = s.phase !== "final";

    if (s.phase === "lobby") renderLobby(s);
    else if (s.phase === "question" || s.phase === "reveal") renderQuestion(s);
    else if (s.phase === "board") renderBoard(s);
    else if (s.phase === "final") renderFinal(s);
  }

  function renderLobby(s) {
    view("v-lobby");
    $("count").textContent = s.players;
    $("count-word").textContent = s.players === 1 ? "player" : "players";
    $("names-empty").hidden = s.players > 0;
    const ids = s.names.map((n) => n.id).join(",");
    if (ids === lobbyIds) return;
    $("names").classList.toggle("many", s.players > 18);   // smaller chips so a big room fits
    lobbyIds = ids;
    $("names").replaceChildren(...s.names.map((p) => {
      const li = el("li", seen.has(p.id) ? null : "new", p.name);
      seen.add(p.id);
      const x = el("button", null, "×");
      x.type = "button";
      x.title = `Remove ${p.name}`;
      x.setAttribute("aria-label", `Remove ${p.name}`);
      x.addEventListener("click", () => {
        if (confirm(`Remove “${p.name}” from the quiz?`)) act({ action: "kick", player: p.id });
      });
      li.append(x);
      return li;
    }));
  }

  function renderQuestion(s) {
    view("v-question");
    $("qnum").textContent = `Question ${s.index + 1} of ${s.total}`;
    $("qtext").textContent = s.question.text;
    if (tilesFor !== `${s.index}:${s.question.text}`) {
      tilesFor = `${s.index}:${s.question.text}`;
      $("answers").replaceChildren(...s.question.choices.map((text, i) => {
        const li = el("li", `hans a${i}`);
        li.append(el("i", "hfill"), el("span", "hlet", LETTERS[i]), el("span", "htxt", text),
                  el("span", "hcount"));
        return li;
      }));
    }
    const tiles = [...$("answers").children];
    if (s.phase === "question") {
      const now = performance.now();
      opensAt = now + s.opensIn;
      endsAt = opensAt + s.remaining;
      $("timer").hidden = false;
      tiles.forEach((t) => {
        t.classList.remove("right", "wrong");
        t.querySelector(".hcount").textContent = "";
        t.querySelector(".hfill").style.width = "0";
      });
      tick();
      return;
    }
    // reveal
    $("timer").hidden = true;
    const answered = s.counts.reduce((a, b) => a + b, 0);
    tiles.forEach((t, i) => {
      const right = i === s.answer;
      t.classList.remove("wait");
      t.classList.toggle("right", right);
      t.classList.toggle("wrong", !right);
      t.querySelector(".hcount").textContent = `${right ? "✓ " : ""}${s.counts[i]}`;
      t.querySelector(".hfill").style.width = `${answered ? (100 * s.counts[i]) / answered : 0}%`;
    });
    const pct = answered ? Math.round((100 * s.counts[s.answer]) / answered) : 0;
    $("status").textContent = answered
      ? `${answered} of ${s.players} answered · ${pct}% got it right`
      : "Nobody answered this one";
  }

  function boardRow(b, i) {
    const li = el("li");
    li.style.setProperty("--i", i);
    li.append(el("span", "hrank", b.rank), el("span", "hname", b.name),
              el("span", "hgain", b.gained ? `+${fmt(b.gained)}` : ""), el("span", "hpts", fmt(b.points)));
    return li;
  }

  function renderBoard(s) {
    view("v-board");
    if (boardFor === s.key) return;
    boardFor = s.key;
    $("board").replaceChildren(...s.board.map(boardRow));
  }

  function renderFinal(s) {
    view("v-final");
    if (boardFor === s.key) return;
    boardFor = s.key;
    const top = s.board.slice(0, 3);
    // Podium order on screen: 2nd, 1st, 3rd.
    $("podium").replaceChildren(...[1, 0, 2].filter((i) => top[i]).map((i) => {
      const b = top[i];
      const d = el("div", `hpod p${i + 1}`);
      d.append(el("div", "hpod-name", b.name), el("div", "hpod-pts", `${fmt(b.points)} pts`),
               el("div", "hpod-block", i + 1));
      return d;
    }));
    $("rest").replaceChildren(...s.board.slice(3).map(boardRow));
  }

  // Every frame during a question: the countdown ring and the "answers open" wait.
  function tick() {
    if (S && S.phase === "question") {
      const now = performance.now();
      const total = S.question.seconds * 1000;
      const waiting = now < opensAt;
      const left = waiting ? total : Math.max(0, endsAt - now);
      [...$("answers").children].forEach((t) => t.classList.toggle("wait", waiting));
      $("secs").textContent = Math.ceil(left / 1000);
      $("timer").style.setProperty("--p", left / total);
      $("timer").classList.toggle("low", !waiting && left <= 5000);
      $("status").textContent = waiting
        ? `Get ready… answers open in ${Math.ceil((opensAt - now) / 1000)}`
        : `${S.answered} of ${S.players} answered`;
    }
  }
  (function frame() { tick(); requestAnimationFrame(frame); })();

  function goNext() {
    if (S && S.phase !== "final" && !$("next").disabled) act({ action: "next", key: S.key });
  }
  $("next").addEventListener("click", goNext);
  $("restart").addEventListener("click", () => {
    if (confirm("Play again? Everyone stays in, and all scores go back to 0.")) act({ action: "restart" });
  });
  function fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen?.();
  }
  $("fs").addEventListener("click", fullscreen);
  document.addEventListener("keydown", (e) => {
    if (e.target.closest("button, input, textarea, select") || e.repeat) return;
    if (e.key === " " || e.key === "Enter" || e.key === "ArrowRight") { e.preventDefault(); goNext(); }
    else if (e.key === "f" || e.key === "F") fullscreen();
  });

  poll();
})();
