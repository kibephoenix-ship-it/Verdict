const views = {
  home: document.getElementById("view-home"),
  nickname: document.getElementById("view-nickname"),
  lobby: document.getElementById("view-lobby"),
  pitch: document.getElementById("view-pitch"),
  judging: document.getElementById("view-judging"),
  verdict: document.getElementById("view-verdict"),
};

let ws = null;
let roomCode = "";
let nickname = "";
let isSoloMode = false;
let timerInterval = null;
let lastJudgment = null;
let lastScenario = "";

function showView(name) {
  Object.values(views).forEach((el) => el.classList.add("hidden"));
  views[name].classList.remove("hidden");
}

function setRoomBadge(code) {
  const badge = document.getElementById("room-badge");
  if (!code) {
    badge.classList.add("hidden");
    return;
  }
  badge.textContent = `ROOM ${code}`;
  badge.classList.remove("hidden");
}

const params = new URLSearchParams(window.location.search);
const queryRoom = (params.get("room") || "").trim().toUpperCase();
if (queryRoom) {
  roomCode = queryRoom;
  setRoomBadge(roomCode);
  showView("nickname");
}

document.getElementById("btn-create-room").addEventListener("click", async () => {
  const res = await fetch("/api/create-room", { method: "POST" });
  const data = await res.json();
  roomCode = data.room_code;
  setRoomBadge(roomCode);
  showView("nickname");
});

document.getElementById("btn-join-code").addEventListener("click", () => {
  const code = document.getElementById("join-code-input").value.trim().toUpperCase();
  if (code.length !== 4) return;
  roomCode = code;
  setRoomBadge(roomCode);
  showView("nickname");
});

document.getElementById("btn-enter-room").addEventListener("click", () => {
  const nick = document.getElementById("nickname-input").value.trim();
  if (!nick || !roomCode) return;
  nickname = nick;
  isSoloMode = false;
  connectSocket(roomCode, nickname);
});

function connectSocket(code, nick) {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${protocol}//${window.location.host}/ws/${code}/${encodeURIComponent(nick)}`);

  ws.onopen = () => {
    const inviteUrl = `${window.location.origin}/?room=${code}`;
    document.getElementById("invite-link-input").value = inviteUrl;
    showView("lobby");
  };

  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.type === "LOBBY_UPDATE") {
      const list = document.getElementById("player-list");
      list.innerHTML = "";
      msg.players.forEach((p) => {
        const li = document.createElement("li");
        li.textContent = p === msg.host ? `${p} (Host)` : p;
        list.appendChild(li);
      });
      const isHost = msg.host === nickname;
      document.getElementById("btn-start-round").classList.toggle("hidden", !isHost);
      document.getElementById("waiting-host-msg").classList.toggle("hidden", isHost);
    } else if (msg.type === "ROUND_STARTED") {
      startPitchPhase(msg.scenario, msg.duration || 25);
    } else if (msg.type === "PLAYER_SUBMITTED") {
      document.getElementById("submit-status").textContent =
        `${msg.submitted_count}/${msg.total_players} submitted`;
    } else if (msg.type === "JUDGING_STARTED") {
      clearInterval(timerInterval);
      showView("judging");
    } else if (msg.type === "VERDICT_READY") {
      renderVerdict(JSON.parse(msg.judgment));
    }
  };

  ws.onclose = () => {
    if (!isSoloMode) {
      alert("Room closed or not found.");
      setRoomBadge("");
      showView("home");
    }
  };
}

document.getElementById("btn-copy-link").addEventListener("click", async () => {
  const link = document.getElementById("invite-link-input").value;
  await navigator.clipboard.writeText(link);
  document.getElementById("btn-copy-link").textContent = "Copied!";
});

document.getElementById("btn-start-round").addEventListener("click", () => {
  ws?.send(JSON.stringify({ type: "START_ROUND" }));
});

document.getElementById("btn-daily-solo").addEventListener("click", async () => {
  isSoloMode = true;
  nickname = "You";
  setRoomBadge("DAILY SOLO");
  const res = await fetch("/api/daily-scenario");
  const data = await res.json();
  startPitchPhase(data.scenario, 30);
});

function startPitchPhase(scenario, seconds) {
  lastScenario = scenario;
  document.getElementById("scenario-text").textContent = scenario;
  document.getElementById("pitch-input").value = "";
  document.getElementById("pitch-input").disabled = false;
  document.getElementById("btn-submit-pitch").disabled = false;
  document.getElementById("submit-status").textContent = isSoloMode ? "Solo Mode" : "0 submitted";
  showView("pitch");

  let remaining = seconds;
  document.getElementById("timer-display").textContent = `${remaining}s`;
  clearInterval(timerInterval);
  timerInterval = setInterval(() => {
    remaining -= 1;
    document.getElementById("timer-display").textContent = `${Math.max(remaining, 0)}s`;
    if (remaining <= 0) {
      clearInterval(timerInterval);
      submitPitch();
    }
  }, 1000);
}

async function submitPitch() {
  const textarea = document.getElementById("pitch-input");
  const btn = document.getElementById("btn-submit-pitch");
  if (textarea.disabled) return;
  textarea.disabled = true;
  btn.disabled = true;
  clearInterval(timerInterval);

  const pitch = textarea.value.trim() || "Stayed silent and hoped nobody noticed.";
  if (isSoloMode) {
    showView("judging");
    const res = await fetch("/api/daily-solo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pitch }),
    });
    const data = await res.json();
    renderVerdict(JSON.parse(data.judgment));
  } else {
    ws?.send(JSON.stringify({ type: "SUBMIT_PITCH", pitch }));
  }
}

document.getElementById("btn-submit-pitch").addEventListener("click", submitPitch);

function renderVerdict(judgment) {
  lastJudgment = judgment;
  document.getElementById("winner-banner").textContent =
    isSoloMode
      ? (judgment.results[0]?.survived ? "VERDICT: SURVIVED" : "VERDICT: COOKED")
      : `ROUND WINNER: ${judgment.winner_name}`;
  document.getElementById("judge-summary").textContent = `"${judgment.judge_summary}"`;

  const container = document.getElementById("verdict-cards");
  container.innerHTML = "";
  judgment.results.forEach((r) => {
    const div = document.createElement("div");
    div.className = "verdict-item";
    div.innerHTML = `
      <strong>${r.player_name}</strong> — <span>${r.score}/100</span>
      <span>(${r.survived ? "Survived" : "Eliminated"})</span>
      <p class="muted">${r.roast}</p>
    `;
    container.appendChild(div);
  });

  document.getElementById("btn-play-again").textContent =
    isSoloMode ? "Back to Home" : "Next Round";
  showView("verdict");
}

document.getElementById("btn-play-again").addEventListener("click", () => {
  if (isSoloMode) {
    isSoloMode = false;
    setRoomBadge("");
    showView("home");
  } else {
    showView("lobby");
  }
});

document.getElementById("btn-share-verdict").addEventListener("click", async () => {
  if (!lastJudgment) return;
  const top = lastJudgment.results[0];
  const blocks = Math.max(1, Math.min(5, Math.round((top?.score || 50) / 20)));
  const bar = "🟩".repeat(blocks) + "⬛".repeat(5 - blocks);
  const text = [
    `VERDICT — ${top?.survived ? "SURVIVED" : "ROASTED"} (${top?.score || 0}/100)`,
    bar,
    `"${top?.roast || lastJudgment.judge_summary}"`,
    `Play: ${window.location.origin}`
  ].join("\n");

  await navigator.clipboard.writeText(text);
  document.getElementById("btn-share-verdict").textContent = "Scorecard Copied!";
});