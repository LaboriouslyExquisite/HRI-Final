// Dr. H3-A1TH dashboard: patient monitor, virtual sensors, operator panel, log.
"use strict";

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const STATION_NAMES = { cpr: "CPR", wound: "Wound care", fluids: "Fluids", epipen: "EpiPen", splinter: "Splinter" };
const PLAY = ["INTRO", "PRACTICE", "STORY", "ACTIVE"];

let ws = null, cfg = null, snap = null, lastSent = "-";
let audioCtx = null;

// ------------------------------------------------------------------ websocket
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/dashboard`);
  ws.onopen = () => { pill("#st-server", "ok", "server"); micEval(); };
  ws.onclose = () => { pill("#st-server", "bad", "server"); micEval(); setTimeout(connect, 1000); };
  ws.onmessage = (e) => handle(JSON.parse(e.data));
}
function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
function cmd(name, args = {}) { send({ cmd: name, args }); }
function sensor(evt) {
  send({ sensor: evt });
  lastSent = JSON.stringify(evt);
  $("#last-sent").textContent = lastSent;
  if ($("#log-sensors").checked) addLog({ kind: "virtual", evt });
}
function pill(sel, cls, text) { const el = $(sel); el.className = "pill " + cls; el.textContent = text; }

// ------------------------------------------------------------------ messages
function handle(m) {
  switch (m.type) {
    case "config": if (m.config) { cfg = m.config; buildStatic(); } break;
    case "snapshot": snap = m; render(); updateLiveMonitor(); micOnSnapshot(); break;
    case "say": onSay(m); break;
    case "health_delta": flashDelta(m.delta); break;
    case "log": addLog(m.entry); break;
    case "pong": $("#ping-out").textContent = `round trip ${m.rtt_ms} ms`; break;
    case "cue": onCue(m.name); break;
    case "heard": onHeard(m); break;
    case "listen_auto": onListenAuto(m); break;
    case "education_answer": onEducationAnswer(m); break;
    case "mac_question_state":
      if (m.stage === "wake" && macRecognition && !macQuestionInProgress) {
        $("#edu-status").textContent = m.paused
          ? "Game paused. Ask your science question."
          : "Listening for your question.";
      }
      break;
  }
}

// ------------------------------------------------------------------ static UI
function buildStatic() {
  const order = cfg.game.challenge_order;
  $("#checklist").innerHTML = order.map((s, i) => `<li data-s="${s}"><span class="box"></span>${i + 1}. ${STATION_NAMES[s]}</li>`).join("");
  $("#skip").innerHTML = order.map((s) => `<option value="${s}">${STATION_NAMES[s]}</option>`).join("");
  const f = cfg.challenges.fluids;
  $("#fl-zone").style.left = f.green_min + "%";
  $("#fl-zone").style.width = (f.green_max - f.green_min) + "%";
  $("#speech-out").value = cfg.speech?.output || "auto";
  $("#wound-thr").textContent = cfg.challenges.wound.prox_covered_above;
  $$(".epi-thr").forEach((e) => (e.textContent = cfg.challenges.epipen.max_angle_from_vertical_deg));
}

// ------------------------------------------------------------------ render snapshot
function fmtTime(s) { s = Math.max(0, Math.ceil(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }

function render() {
  const s = snap;
  const h = s.health;
  $("#health-fill").style.width = h + "%";
  $("#health-fill").className = s.mood;
  $("#health-num").textContent = Math.round(h);
  $("#v-hr").textContent = s.vitals.hr || "--";
  $("#v-spo2").textContent = s.vitals.spo2 || "--";
  $("#v-bp").textContent = s.vitals.hr ? s.vitals.bp : "--";
  $("#timer").textContent = fmtTime(s.time_left);
  $("#timer").className = "timer" + (s.time_left < 30 && PLAY.includes(s.phase) ? " low" : "") + (s.paused ? " paused" : "");
  $("#tokens").innerHTML = s.order.map((st) => `<span class="tok ${s.completed.includes(st) ? "on" : ""}">✚</span>`).join("");
  $$("#checklist li").forEach((li) => {
    const st = li.dataset.s;
    li.className = s.completed.includes(st) ? "done" : (st === s.station && PLAY.includes(s.phase) ? "now" : "");
  });
  $$(".stop-game").forEach((b) => (b.disabled = s.phase === "IDLE"));
  $$(".start-game").forEach((b) => (b.disabled = PLAY.includes(s.phase)));
  $("#btn-start").disabled = PLAY.includes(s.phase);
  $("#st-phase").textContent = s.paused ? "PAUSED" : s.phase;
  $("#st-phase").className = "pill " + (s.paused ? "warn" : PLAY.includes(s.phase) ? "ok" : "dim");
  const r = s.robot;
  if (r.connected) pill("#st-robot", r.dry_run ? "warn" : "ok", r.dry_run ? "robot (dry-run)" : "robot");
  else pill("#st-robot", "bad", "robot");
  const piAge = s.sensor_sources.pi;
  if (piAge !== undefined && piAge < 5) pill("#st-pi", "ok", "pi"); else pill("#st-pi", "dim", "pi");
  $("#robot-info").textContent = r.connected
    ? `connected since ${r.since} · ${r.name || "reachy"} · sdk ${r.sdk || "?"} · voice: ${r.tts || "?"}${r.dry_run ? " · DRY RUN (no motors)" : ""}`
    : "not connected. Run ./run_robot.sh on the Reachy (see README).";
  // current station
  const st = s.station;
  const sp = s.story && s.story.practice_station;
  if (s.phase === "PRACTICE" || s.phase === "STORY") {
    $("#current-title").textContent = s.phase === "PRACTICE"
      ? `Practice round · ${sp ? STATION_NAMES[sp] : "starting"}` + (s.story.practice_left != null ? ` · ${Math.ceil(s.story.practice_left)}s to try` : " · listen")
      : "Dr. H3-A1TH is telling the patient stories";
    $("#role-chip").textContent = "";
  } else if (PLAY.includes(s.phase) && st) {
    $("#current-title").textContent = `${s.tokens}/${s.order.length} treated · working on ${STATION_NAMES[st]}` + (s.completed.includes(st) ? " ✓" : "");
    $("#role-chip").textContent = s.role ? s.role + " leads" : "";
    $("#role-chip").className = "chip " + (s.role || "").toLowerCase();
  } else {
    $("#current-title").textContent = { IDLE: "Waiting to start", DEBRIEF: "Debrief", END: "Game over" }[s.phase] || s.phase;
    $("#role-chip").textContent = "";
  }
  $("#hint-dots").textContent = s.hint_level ? "hint " + "●".repeat(s.hint_level) : "";
  $("#station-view").innerHTML = PLAY.includes(s.phase) && st ? stationView(st, s.station_display[st]) : "";
  $("#ask-current").disabled = !(PLAY.includes(s.phase) && st);
  if (s.subtitle) $("#subtitle").textContent = s.subtitle;
  // overlay
  if (s.outcome && (s.phase === "DEBRIEF" || s.phase === "END")) {
    const t = { win: "PATIENT SAVED!", lose: "PATIENT LOST", timeup: "TIME'S UP", rescue: "RESCUE CALLED" }[s.outcome];
    $("#overlay").className = "overlay " + s.outcome;
    $("#overlay-text").textContent = t;
    $("#overlay-sub").textContent = `${s.tokens}/${s.order.length} procedures · ${fmtTime(s.elapsed)} played · ${s.mistakes} mistakes`;
  } else $("#overlay").className = "overlay hidden";
  // sensors tab highlight + readouts
  $$(".sensor").forEach((c) => c.classList.toggle("live", c.dataset.station === st && s.phase === "ACTIVE"));
  for (const k of Object.keys(s.station_display)) {
    const el = $("#ro-" + k); if (el) el.textContent = JSON.stringify(s.station_display[k]);
  }
  {
    const e = s.station_display.epipen, w = s.station_display.wound, sp = s.station_display.splinter;
    const live = s.phase === "ACTIVE" ? STATION_NAMES[s.station] : "-";
    $("#woz-status").textContent = `live station: ${live} · EpiPen tilt ${e ? e.angle : "?"}° ${e && e.straight ? "(straight)" : "(tilted)"}${administering ? " · ADMINISTERING " + (e ? e.held : 0) + "s" : ""} · wound distance ${w ? w.prox : "?"}${w && w.covered ? " (covered)" : ""} · skin touches ${sp ? sp.edge_touches : 0}`;
  }
  const fl = s.station_display.fluids;
  if (fl) { $("#fl-fill").style.width = Math.min(100, fl.level) + "%"; flLevel = fl.level; }
  $("#stats").textContent = `phase ${s.phase} · health ${h} (${s.mood}) · tokens ${s.tokens}/${s.order.length} · mistakes ${s.mistakes} · clock ${fmtTime(s.elapsed)} / ${fmtTime(s.max_seconds)} · players ${s.players} · voice → ${s.speaker}`
    + (s.story && s.story.scenarios.length ? ` · ${s.story.patient}: ${s.story.scenarios.map((x) => `${x.problem} → ${STATION_NAMES[x.station]}`).join(", ")} · wrong stations ${s.story.wrong_stations}` : "");
}

// ------------------------------------------------------------------ curriculum assistant
function showSources(target, sources) {
  target.replaceChildren();
  for (const source of sources) {
    const link = document.createElement("a");
    link.href = source.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = source.title;
    target.append(link, document.createTextNode(" "));
  }
}

function speakOnMac(text) {
  if (!window.speechSynthesis) return false;
  const spoken = text.replace(/\s*\[\d+(?:\s*,\s*\d+)*\]/g, "");
  const utterance = new SpeechSynthesisUtterance(spoken);
  utterance.onerror = () => {
    $("#edu-status").textContent = "Browser speech failed. Try Test dashboard speech and check your Mac audio output.";
  };
  if (macQuestionInProgress) {
    macAnswerPlayback = new Promise((resolve) => {
      utterance.addEventListener("end", resolve, { once: true });
      utterance.addEventListener("error", resolve, { once: true });
    });
  }
  speechSynthesis.cancel();
  speechSynthesis.speak(utterance);
  return true;
}

function speakOnDashboard(text) {
  if (!window.speechSynthesis || snap?.robot?.connected) return false;
  speechSynthesis.cancel();
  speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  return true;
}

async function loadEducationSources() {
  const list = $("#edu-source-list");
  try {
    const response = await fetch("/api/education/sources");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const sources = await response.json();
    showSources(list, sources);
  } catch (error) {
    list.textContent = `Could not load curriculum sources: ${error.message}`;
  }
}

async function askEducation(question = $("#edu-question").value) {
  const askButton = $("#edu-ask");
  const status = $("#edu-status");
  const station = $("#edu-station").value || null;
  const text = question.trim();
  if (!text) {
    status.textContent = "Enter a question first.";
    return;
  }
  askButton.disabled = true;
  status.textContent = "Retrieving curriculum passages and asking Ollama…";
  $("#edu-answer").textContent = "";
  $("#edu-references").textContent = "";
  $("#edu-answer-sources").replaceChildren();
  try {
    const response = await fetch("/api/education/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: text, station }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `HTTP ${response.status}`);
    renderAnswer(result);
  } catch (error) {
    status.textContent = `Could not answer the question: ${error.message}`;
  } finally {
    askButton.disabled = false;
  }
}

function renderAnswer(result) {
    const status = $("#edu-status");
    $("#edu-answer").textContent = result.answer;
    $("#edu-references").textContent = result.references.length
      ? "Retrieved passages: " + result.references.map((r) => `${r.source} · ${r.reference}`).join("; ")
      : "No supporting passage was retrieved.";
    showSources($("#edu-answer-sources"), result.sources);
    status.textContent = "Answer ready.";
  if (result.speaker === "dashboard" || result.speaker === "both") {
    if ($("#edu-speak").checked && !speakOnMac(result.answer)) {
      status.textContent = "Answer ready. Browser speech is unavailable.";
    }
    return;
  }
    if (result.speaker === "robot") {
      if (window.speechSynthesis) speechSynthesis.cancel();
    } else if ($("#edu-speak").checked && result.speaker === "dashboard") {
      speakOnDashboard(result.answer);
    }
}

$("#edu-speech-test").onclick = () => {
  if (snap?.robot?.connected) {
    $("#edu-status").textContent = speakOnMac("Reachy Mini dashboard speech is working.")
      ? "Dashboard speech test started."
      : "Speech synthesis is not available in this browser.";
    return;
  }
  if (snap?.robot?.connected) {
    $("#edu-status").textContent = "Reachy is connected; use Operator → Say test line.";
    return;
  }
  $("#edu-status").textContent = speakOnDashboard("Reachy Mini dashboard speech is working.")
    ? "Dashboard speech test started."
    : "Speech synthesis is not available in this browser.";
};
$("#edu-form").addEventListener("submit", (event) => {
  event.preventDefault();
  askEducation();
});
$("#edu-hint").onclick = () => {
  const station = $("#edu-station").value || (snap && PLAY.includes(snap.phase) ? snap.station : "");
  if (!station) {
    $("#edu-status").textContent = "Choose a procedure to get a science hint.";
    return;
  }
  $("#edu-station").value = station;
  askEducation(`Give one short grade 7-8 science hint connecting the ${STATION_NAMES[station]} simulation to its science concept. Do not give medical-care instructions.`);
};
$("#ask-current").onclick = () => {
  if (!snap || !PLAY.includes(snap.phase) || !snap.station) return;
  $("#edu-station").value = snap.station;
  $("#edu-question").value = "";
  selectTab("learn");
  $("#edu-question").focus();
};
// hold-to-talk: the robot mic records while the button is held, ElevenLabs Scribe transcribes,
// then the text goes through the normal Ask Ollama path (answer spoken by the robot)
let listening = false;
function listenStart(e) {
  e.preventDefault();
  if (macRecognition) {
    armMacQuestion?.();
    return;
  }
  if (listening) return;
  listening = true;
  $$(".hold-ask").forEach((b) => { b.classList.add("listening"); b.textContent = "🔴 Listening… release when done"; });
  $("#edu-status").textContent = "Reachy is listening.";
  send({ listen: true });
}
function listenStop() {
  if (!listening) return;
  listening = false;
  $$(".hold-ask").forEach((b) => { b.classList.remove("listening"); b.textContent = "🎤 Hold to ask Reachy"; });
  $("#edu-status").textContent = "Turning speech into text…";
  send({ listen: false });
}
function onHeard(m) {
  if (listening) listenStop();
  if (m.wake) {
    $("#edu-status").textContent = "Reachy heard “Hey H3” and is waiting for the question…";
    micLog("info", "Heard “Hey H3”, waiting for the question");
    return;
  }
  if (m.error || !m.text) {
    $("#edu-status").textContent = m.error || "No words heard.";
    micIssue(m.error || "No words heard");
    return;
  }
  micOk(`Heard question: “${m.text}”`);
  // the server asks Ollama and the robot speaks; every dashboard just shows it
  $("#edu-question").value = m.text;
  $("#edu-answer").textContent = "";
  $("#edu-references").textContent = "";
  $("#edu-answer-sources").replaceChildren();
  $("#edu-status").textContent = `Heard: “${m.text}” — asking Ollama…`;
}
function onEducationAnswer(m) {
  if (m.error) {
    $("#edu-status").textContent = `Could not answer “${m.question}”: ${m.error}`;
    micIssue(`Could not answer “${m.question}”: ${m.error}`);
    return;
  }
  $("#edu-question").value = m.question;
  renderAnswer(m);
}
let macRecognition = null;
let armMacQuestion = null;
let macQuestionInProgress = false;
let macAnswerPlayback = null;

function startMacHandsFree(oneShot = false) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const toggle = $("#edu-handsfree");
  const status = $("#edu-status");
  if (!Recognition || !window.isSecureContext) {
    status.textContent = "Mac microphone speech recognition needs a supported browser on localhost or HTTPS. You can still type a question.";
    mic.macFail = "Mac mic needs Chrome/Safari on localhost or HTTPS";
    micLog("error", status.textContent);
    micEval();
    return;
  }

  const recognition = new Recognition();
  recognition.lang = "en-US";
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 5;
  let wakeUntil = 0;
  let greetingUntil = 0;
  let answering = false;
  let oneShotTimeout;
  armMacQuestion = () => {
    if (answering) return;
    if (ws?.readyState !== 1) {
      status.textContent = "The game server is disconnected.";
      return;
    }
    wakeUntil = Date.now() + 10000;
    greetingUntil = 0;
    send({ mac_question: "wake" });
    status.textContent = "Listening for your question.";
    if (oneShot) {
      clearTimeout(oneShotTimeout);
      oneShotTimeout = setTimeout(() => {
        if (macRecognition === recognition && !answering) {
          stopMacHandsFree("No question heard. Press Hey H3 to try again.");
        }
      }, 10000);
    }
  };
  const start = () => {
    try {
      recognition.start();
    } catch (error) {
      stopMacHandsFree("Could not start the Mac microphone: " + error.message);
    }
  };
  recognition.onstart = () => {
    if (!oneShot) { mic.macOn = true; mic.macFail = null; micEval(); }
    if (oneShot) return;
    status.textContent = "Mac microphone on. Say “Hey H3” followed by your question.";
  };
  recognition.onend = () => {
    if (macRecognition === recognition) start();
  };
  recognition.onnomatch = () => {
    if (macRecognition === recognition && !answering) {
      status.textContent = "The Mac microphone did not recognize those words. Try Hold to ask Reachy.";
    }
  };
  recognition.onerror = (event) => {
    if (macRecognition !== recognition || ["no-speech", "aborted"].includes(event.error)) return;
    if (!oneShot) mic.macFail = "Mac mic error: " + event.error;
    micLog("error", "Mac speech recognition error: " + event.error);
    stopMacHandsFree(
      ["not-allowed", "service-not-allowed"].includes(event.error)
        ? "Microphone access was blocked. Allow it in your browser and Mac settings, then turn hands-free on again."
        : "Mac speech recognition failed (" + event.error + "). You can still type a question."
    );
  };
  recognition.onresult = async (event) => {
    for (let index = event.resultIndex; index < event.results.length; index++) {
      const result = event.results[index];
      if (answering || macRecognition !== recognition) continue;
      const now = Date.now();
      const playing = PLAY.includes(snap?.phase);
      const wake = playing
        ? /\b(?:hey|hi)[\s,–-]+(?:h|aitch|age|aych|eich)[\s.-]*(?:3|three)\b[\s,.:!?–-]*/i
        : /^(?:hey|hi)[\s,–-]+(?:h|aitch|age|aych|eich)[\s.-]*(?:3|three)\b[\s,.:!?–-]*/i;
      const shortWake = /^(?:h\s*[-.]?\s*3|h\s+three|aitch\s+three)\b[\s,.:!?–-]*/i;
      const alternatives = Array.from(result, (item) => item.transcript.trim());
      const transcripts = now <= greetingUntil
        ? alternatives.concat(alternatives.map((text) => "Hey " + text))
        : alternatives;
      const fullTranscript = transcripts.find((text) => wake.test(text));
      const shortTranscript = playing ? alternatives.find((text) => shortWake.test(text)) : undefined;
      const transcript = fullTranscript || shortTranscript || alternatives[0] || "";
      const wakeMatch = wake.exec(transcript) || (shortTranscript && shortWake.exec(transcript));
      const woke = Boolean(wakeMatch);
      const greeting = playing ? /\b(?:hey|hi)[\s,.!?]*$/i : /^(?:hey|hi)[\s,.!?]*$/i;
      if (result.isFinal && !woke && greeting.test(transcript)) {
        greetingUntil = now + 2500;
        continue;
      }
      if (woke && Date.now() >= wakeUntil) {
        wakeUntil = Date.now() + 10000;
        if (ws?.readyState !== 1) {
          wakeUntil = 0;
          status.textContent = "Heard “Hey H3,” but the game server is disconnected.";
          continue;
        }
        send({ mac_question: "wake" });
        status.textContent = "Heard “Hey H3.” Waiting for the game server.";
      }
      if (!result.isFinal) continue;
      if (!woke && Date.now() > wakeUntil) {
        if (playing && transcript) {
          status.textContent = `Mac heard “${transcript.slice(0, 100)}”. Use Hold to ask Reachy to skip the wake phrase.`;
        }
        continue;
      }
      const questionStart = wakeMatch ? wakeMatch.index + wakeMatch[0].length : 0;
      const question = transcript.slice(questionStart).trim().slice(0, 500);
      if (!question) {
        continue;
      }
      greetingUntil = 0;
      wakeUntil = 0;
      answering = true;
      clearTimeout(oneShotTimeout);
      macQuestionInProgress = true;
      macAnswerPlayback = null;
      send({ mac_question: "answer" });
      $("#edu-question").value = question;
      try {
        await askEducation(question);
        await macAnswerPlayback;
      } finally {
        macQuestionInProgress = false;
        macAnswerPlayback = null;
        if (oneShot && macRecognition === recognition) {
          stopMacHandsFree(status.textContent);
        } else {
          send({ mac_question: "done" });
        }
        answering = false;
      }
      return;
    }
  };
  macRecognition = recognition;
  $$(".hold-ask").forEach((b) => { b.disabled = false; });
  start();
}

function stopMacHandsFree(message) {
  const recognition = macRecognition;
  macRecognition = null;
  armMacQuestion = null;
  recognition?.abort();
  if (!macQuestionInProgress) send({ mac_question: "done" });
  mic.macOn = false;
  $$(".hold-ask").forEach((b) => { b.disabled = false; });
  if (message) $("#edu-status").textContent = message;
  micEval();
}

// ------------------------------------------------------------------ mic switch (header)
// Knob = whether hands-free "Hey H3" is on. Colour = health:
//   green  on and listening       yellow  on, but something went wrong (see Log)
//   red    off, or on and not working (no mic / no server)
// Reachy's mic is always used when Reachy is connected; the Mac mic is only a fallback without a robot.
const mic = { want: false, mode: null, robotOk: undefined, macOn: false, macFail: null, issue: null, state: null };
const MIC_COPY = { off: "Off", pending: "Starting…", ok: "Listening", warn: "Check mic", fail: "Not working" };
function micLog(level, msg) {
  addLog({ kind: "mic", level, msg, source: "dashboard", clock: snap?.elapsed, phase: snap?.phase });
}
function micIssue(msg) {
  micLog("warn", msg);
  if (!mic.want) return;
  mic.issue = msg;
  micEval();
}
function micOk(msg) {
  micLog("ok", msg);
  if (mic.issue) { mic.issue = null; micEval(); }
}
function setMic(state, reason) {
  const box = $("#mic");
  box.dataset.state = state;
  box.dataset.on = mic.want ? "1" : "0";
  $("#mic-toggle").setAttribute("aria-checked", String(mic.want));
  const where = mic.mode === "mac" ? "Mac mic" : "Reachy mic";
  $("#mic-label").textContent = state === "ok" ? `Listening · ${where}` : (reason || MIC_COPY[state]);
  $("#mic-label").title = reason || "";
  $("#edu-handsfree").checked = mic.want;
  $$(".hold-ask").forEach((b) => { b.disabled = mic.want && mic.mode === "robot"; });
  const key = state + "|" + reason;
  if (key === mic.state) return;
  const prev = mic.state;
  mic.state = key;
  if (prev !== null) micLog(state === "fail" ? "error" : state === "warn" ? "warn" : "info", `Mic ${MIC_COPY[state].toLowerCase()}${reason ? ": " + reason : ""}`);
}
function micEval() {
  if (!mic.want) return setMic("off", "");
  if (ws?.readyState !== 1) return setMic("fail", "Game server disconnected");
  if (mic.mode === "robot") {
    if (!snap?.robot?.connected) return setMic("warn", "Waiting for Reachy to connect");
    if (mic.robotOk === false) return setMic("fail", "Reachy’s microphone is not available");
    if (mic.robotOk !== true) return setMic("pending", "Starting Reachy mic…");
  } else {
    if (mic.macFail) return setMic("fail", mic.macFail);
    if (!mic.macOn) return setMic("pending", "Starting Mac mic…");
  }
  if (mic.issue) return setMic("warn", mic.issue);
  setMic("ok", "");
}
function micSwitch(on) {
  mic.want = on;
  mic.issue = null;
  mic.macFail = null;
  if (!on) {
    if (macRecognition) stopMacHandsFree("");
    send({ listen_auto: false });
    mic.mode = null;
  } else if (snap?.robot?.connected) {
    micUseRobot();
  } else {
    mic.mode = "mac";
    micLog("info", "Reachy is not connected, so the Mac mic is used until it connects");
    startMacHandsFree();
  }
  micEval();
}
function micUseRobot() {
  if (macRecognition) stopMacHandsFree("");
  mic.mode = "robot";
  mic.robotOk = undefined;
  send({ listen_auto: true });
}
function micOnSnapshot() {
  const robot = !!snap?.robot?.connected;
  if (mic.robotConnected !== undefined && robot !== mic.robotConnected) {
    micLog(robot ? "info" : "warn", robot ? "Reachy connected" : "Reachy disconnected");
    if (!robot) mic.robotOk = undefined;
    // Reachy (re)connected: its mic takes over from the Mac mic
    if (robot && mic.want && mic.mode === "mac") micUseRobot();
  }
  mic.robotConnected = robot;
  micEval();
}
function onListenAuto(m) {
  if (mic.mode === "mac") return;
  if ("mic_ok" in m) mic.robotOk = m.mic_ok == null ? undefined : !!(m.mic_ok && m.on);
  if (m.on && !mic.want) { mic.want = true; mic.mode = "robot"; }
  else if (!m.on && mic.want && m.mic_ok !== false) { mic.want = false; mic.mode = null; }
  if (m.on && m.mic_ok === false) micLog("error", "Reachy could not start its microphone");
  micEval();
}
$("#mic-toggle").addEventListener("click", () => micSwitch(!mic.want));
$("#mic-label").addEventListener("click", () => {
  if (!["warn", "fail"].includes($("#mic").dataset.state)) return;
  selectTab("log");
  $("#log .ln.mic")?.classList.add("flash");
});
$("#edu-handsfree").addEventListener("change", (e) => micSwitch(e.target.checked));
// every status line from the voice flow also lands in the Log tab
let lastEduStatus = "";
new MutationObserver(() => {
  const text = $("#edu-status").textContent.trim();
  if (text && text !== lastEduStatus) micLog("info", text);
  lastEduStatus = text;
  $("#woz-voice-status").textContent = text;            // Operator tab copy of the voice status
}).observe($("#edu-status"), { childList: true, characterData: true, subtree: true });
new MutationObserver(() => {
  $("#woz-voice-answer").textContent = $("#edu-answer").textContent.trim();
}).observe($("#edu-answer"), { childList: true, characterData: true, subtree: true });
$$(".hold-ask").forEach((b) => b.addEventListener("pointerdown", listenStart));
function triggerMacQuestion() {
  if (ws?.readyState !== 1) {
    $("#edu-status").textContent = "The game server is disconnected.";
    return;
  }
  if (snap?.robot?.connected) {
    if (macRecognition) stopMacHandsFree("");
    send({ listen_arm: true });
    $("#edu-status").textContent = "Reachy is listening for your question…";
    return;
  }
  if (!macRecognition) startMacHandsFree(true);
  armMacQuestion?.();
}
$("#edu-wake").addEventListener("click", triggerMacQuestion);
$$(".hold-ask").forEach((b) => {
  b.addEventListener("click", (event) => {
    if (event.detail === 0 && macRecognition) armMacQuestion?.();
  });
  ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => b.addEventListener(ev, listenStop));
});
loadEducationSources();

function bar(v, max) { const p = Math.max(0, Math.min(100, (100 * v) / max)); return `<div class="mini"><div style="width:${p}%"></div></div>`; }

function stationView(st, d) {
  if (!d) return "";
  switch (st) {
    case "cpr": return `<div class="sv">Good compressions <b>${d.good}/${d.target}</b>${bar(d.good, d.target)}<div class="dim">rate ${d.bpm || "-"} bpm (aim 100–120)</div></div>`;
    case "wound": return `<div class="sv">Wound covered <b>${d.held}/${d.target}s</b>${bar(d.held, d.target)}<div class="dim">${d.covered ? "covered, keep it there" : "not covered yet"} · distance reading ${d.prox}</div></div>`;
    case "fluids": return `<div class="sv">IV level <b>${d.level}%</b> (green ${d.green_min}–${d.green_max})${bar(d.held, d.target)}<div class="dim">held in green ${d.held}/${d.target}s</div></div>`;
    case "epipen": return `<div class="sv">Tilt <b>${d.angle}°</b> ${d.straight ? "✓ straight" : "✗ tilted"} (max ${d.max_angle}°)${bar(d.held, d.target)}<div class="dim">${d.pressed ? `in the leg: straight for ${d.held}/${d.target}s` : "not administered yet"}</div></div>`;
    case "splinter": return `<div class="sv">${d.touching ? "Ouch! Off the skin!" : "Pull the splinter out with the tweezers"}<div class="dim">skin touches: ${d.edge_touches}</div></div>`;
  }
  return "";
}

let deltaTimer = null;
function flashDelta(d) {
  const el = $("#health-delta");
  el.textContent = (d > 0 ? "+" : "") + d;
  el.className = "delta show " + (d > 0 ? "up" : "down");
  document.body.classList.remove("hit", "heal");
  void document.body.offsetWidth;
  document.body.classList.add(d > 0 ? "heal" : "hit");
  clearTimeout(deltaTimer);
  deltaTimer = setTimeout(() => (el.className = "delta"), 1200);
}

// ------------------------------------------------------------------ speech
function onSay(m) {
  if (m.text) $("#subtitle").textContent = m.text;
  const here = m.speaker === "dashboard" || m.speaker === "both";
  if (!here || !$("#dash-voice").checked || !m.text || !window.speechSynthesis) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(m.text);
  u.rate = 1.05; u.pitch = 1.15;
  speechSynthesis.speak(u);
}

// ------------------------------------------------------------------ sounds + ECG
function ctx() { if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)(); return audioCtx; }
function beep(freq = 880, dur = 0.07, vol = 0.08) {
  if (!$("#beeps").checked) return;
  try {
    const c = ctx(), o = c.createOscillator(), g = c.createGain();
    o.frequency.value = freq; g.gain.value = vol;
    o.connect(g); g.connect(c.destination); o.start(); o.stop(c.currentTime + dur);
  } catch (e) { /* audio blocked until first click */ }
}
function onCue(name) {
  if (name === "cpr_press") beep(520, 0.05, 0.06);
  if (name === "ouch") beep(220, 0.25, 0.1);
  if (name === "count_start") beep(660, 0.1, 0.08);
}

const ecg = $("#ecg"), g2 = ecg.getContext("2d");
let ecgX = 0, beatPhase = 0, lastFrame = performance.now(), lastY = 80, metroPhase = 0;
function ecgShape(p) { // p in [0,1) within one beat
  if (p < 0.08) return Math.sin(p / 0.08 * Math.PI) * 6;           // P wave
  if (p < 0.14) return 0;
  if (p < 0.16) return -8;                                           // Q
  if (p < 0.19) return 55;                                           // R
  if (p < 0.22) return -15;                                          // S
  if (p < 0.34) return 0;
  if (p < 0.5) return Math.sin((p - 0.34) / 0.16 * Math.PI) * 12;   // T
  return 0;
}
function frame(now) {
  const dt = Math.min(0.1, (now - lastFrame) / 1000); lastFrame = now;
  const live = snap && PLAY.includes(snap.phase) && !snap.paused;
  const hr = snap && snap.vitals.hr ? snap.vitals.hr : 0;
  const speed = 160; // px per second
  const steps = Math.max(1, Math.round(dt * speed));
  const col = !snap ? "#3a3" : snap.mood === "urgent" ? "#ff4d4d" : snap.mood === "concerned" ? "#ffcc33" : "#33ff88";
  for (let i = 0; i < steps; i++) {
    const before = beatPhase;
    if (hr > 0) beatPhase = (beatPhase + (hr / 60) * (dt / steps)) % 1;
    if (live && hr > 0 && before < 0.17 && beatPhase >= 0.17) beep(snap.mood === "urgent" ? 1040 : 880, 0.05, 0.05);
    const y = 100 - (hr > 0 ? ecgShape(beatPhase) : 0);
    g2.fillStyle = "#000"; g2.fillRect(ecgX, 0, 14, ecg.height);
    g2.strokeStyle = col; g2.lineWidth = 2; g2.beginPath();
    g2.moveTo(ecgX - 1, lastY); g2.lineTo(ecgX, y); g2.stroke();
    lastY = y; ecgX = (ecgX + 1) % ecg.width;
  }
  // dashboard metronome click while CPR is active (the robot head-bobs to the same beat)
  if (live && snap.phase === "ACTIVE" && snap.station === "cpr" && cfg) {
    const before = metroPhase;
    metroPhase = (metroPhase + (cfg.challenges.cpr.metronome_bpm / 60) * dt) % 1;
    if (metroPhase < before) beep(1500, 0.02, 0.03);
  }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// ------------------------------------------------------------------ virtual sensors (same JSON as pi/sensor_node.py)
const V = { prox: 0, covered: false, angle: 60, shake: false, cprTimer: null, usedWound: false, usedEpi: false };
let flLevel = 20;

function woundReading() {
  sensor({ station: "wound", type: "reading", prox: V.prox });
}
function imuReading() {
  sensor({ station: "epipen", type: "imu", angle_deg: V.angle, gyro_dps: 3 + Math.random() * 4 });
}
function piConnected() { return snap && snap.sensor_sources && snap.sensor_sources.pi !== undefined && snap.sensor_sources.pi < 5; }
// like the real Pi, stream the analogue sensors a few times per second. Every condition is live at
// once, so only stream a sensor after its control here was used (or the autopilot drives it);
// paused while the real Pi is connected so the two don't fight, unless the checkbox says otherwise.
setInterval(() => {
  if (!snap || !["PRACTICE", "ACTIVE"].includes(snap.phase)) return;   // practice uses the sensors too
  if (piConnected() && !$("#virt-stream").checked && auto.mode === "off") return;
  if (V.usedWound || (auto.mode !== "off" && auto.station === "wound")) woundReading();
  if (V.usedEpi || (auto.mode !== "off" && auto.station === "epipen")) imuReading();
}, 250);

function cprPress() { sensor({ station: "cpr", type: "press" }); }
// story mode: practice-round controls (gauze left on, CPR timer, EpiPen held) must not carry into the game
let lastPhaseSeen = null;
setInterval(() => {
  if (!snap) return;
  if (snap.phase === "ACTIVE" && lastPhaseSeen && lastPhaseSeen !== "ACTIVE" && auto.mode === "off") {
    setCprBpm(0); setWound(false, 0); administer(false); V.usedWound = false; V.usedEpi = false;
  }
  lastPhaseSeen = snap.phase;
}, 200);
function setCprBpm(bpm) {
  clearInterval(V.cprTimer); V.cprTimer = null;
  $("#cpr-bpm").value = String(bpm);
  if (bpm > 0) V.cprTimer = setInterval(cprPress, 60000 / bpm);
}
function turn(delta) { sensor({ station: "fluids", type: "turn", delta }); }
function woundThr() { return cfg ? cfg.challenges.wound.prox_covered_above : 300; }
function setWound(covered, prox) {
  if (prox === undefined) prox = covered ? woundThr() * 3 : 0;
  V.covered = covered; V.prox = prox; V.usedWound = true;
  $("#wound-prox").value = prox; $("#wound-prox-v").textContent = prox;
  woundReading();
}
function setAngle(a) { V.angle = a; V.usedEpi = true; $("#epi-angle").value = a; $("#epi-angle-v").textContent = a + "°"; imuReading(); }
function setShake() {}
// Wizard-of-Oz: EpiPen "administered" is held by the operator; splinter removal is a click
let administering = false;
function administer(on) {
  if (on === administering) return;
  administering = on;
  $$(".administer").forEach((b) => b.classList.toggle("holding", on));
  if (on) imuReading();
  cmd("epipen_administer", { on });
}
function splinterRemoved() { cmd("splinter_removed"); }
function touch(pad, electrode) { sensor({ station: "splinter", type: "touch", pad, electrode }); setTimeout(() => sensor({ station: "splinter", type: "release", pad, electrode }), 400); }

$("#cpr-press").onclick = cprPress;
$("#cpr-bpm").onchange = (e) => setCprBpm(+e.target.value);
$("#wound-prox").oninput = (e) => setWound(+e.target.value >= woundThr(), +e.target.value);
$("#wound-quick").onclick = () => setWound(true);
$("#wound-lift").onclick = () => setWound(false, 0);
$$("[data-turn]").forEach((b) => (b.onclick = () => turn(+b.dataset.turn)));
$("#epi-angle").oninput = (e) => setAngle(+e.target.value);
$("#epi-straight").onclick = () => setAngle(0);
$$(".administer").forEach((b) => {
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture && b.setPointerCapture(e.pointerId); administer(true); });
  ["pointerup", "pointercancel", "lostpointercapture"].forEach((ev) => b.addEventListener(ev, () => administer(false)));
});
$$(".splinter-removed").forEach((b) => (b.onclick = splinterRemoved));
$$("[data-edge]").forEach((b) => (b.onclick = () => touch("edge", +b.dataset.edge)));
window.addEventListener("blur", () => administer(false));

// ------------------------------------------------------------------ autopilot (whole-game tests)
const auto = { mode: "off", station: null, t0: 0, flags: {} };
function autoStatus(t) { $("#auto-status").textContent = t; }
$$("[data-auto]").forEach((b) => (b.onclick = () => {
  auto.mode = b.dataset.auto; auto.station = null; setCprBpm(0);
  autoStatus(auto.mode === "off" ? "" : `autopilot: ${auto.mode}. Press Start on the Operator tab (or it starts now).`);
  if (auto.mode !== "off" && snap && (snap.phase === "IDLE" || snap.phase === "END")) cmd("start", { players: +$("#players").value });
}));

setInterval(() => {
  if (auto.mode === "off" || auto.mode === "idle" || !snap) return;
  if (snap.phase !== "ACTIVE" || snap.paused) { if (V.cprTimer) setCprBpm(0); return; }
  // every condition is live at once; this autopilot team works through the untreated ones
  const st = snap.order.find((c) => !snap.completed.includes(c)), now = performance.now() / 1000;
  if (!st) return;
  if (st !== auto.station) { auto.station = st; auto.t0 = now; auto.flags = {}; setCprBpm(0); setWound(false, 0); setAngle(60); administer(false); }
  const t = now - auto.t0, F = auto.flags;
  const once = (k, fn) => { if (!F[k]) { F[k] = 1; fn(); } };
  const lvl = flLevel;
  if (auto.mode === "perfect") {
    if (st === "cpr") once("go", () => setCprBpm(110));
    if (st === "wound") once("go", () => setWound(true));
    if (st === "fluids") { if (lvl < 60) turn(1); }
    if (st === "epipen") { once("a", () => setAngle(0)); if (t > 0.6) once("p", () => administer(true)); }
    if (st === "splinter") { if (t > 1.5) once("r", splinterRemoved); }
    autoStatus(`autopilot perfect → ${STATION_NAMES[st]}`);
  } else if (auto.mode === "struggling") {
    // stalls long enough to hear a hint, makes one mistake, then gets it right
    const wait = 17;
    if (t < wait) { autoStatus(`autopilot struggling → stuck on ${STATION_NAMES[st]} (${Math.ceil(wait - t)}s)`); return; }
    autoStatus(`autopilot struggling → ${STATION_NAMES[st]} (mistake, then fix)`);
    if (st === "cpr") { once("fast", () => setCprBpm(150)); if (t > wait + 4) once("ok", () => setCprBpm(110)); }
    if (st === "wound") { once("p1", () => setWound(true)); if (t > wait + 1.8) once("lift", () => setWound(false, 0)); if (t > wait + 3) once("p2", () => setWound(true)); }
    if (st === "fluids") { if (!F.over) { if (lvl < 92) turn(4); else F.over = 1; } else if (lvl > 66) turn(-1); }
    if (st === "epipen") { once("tilt", () => setAngle(45)); if (t > wait + 0.5) once("bad", () => administer(true)); if (t > wait + 3) once("st", () => setAngle(0)); }
    if (st === "splinter") { once("edge", () => touch("edge", 7)); if (t > wait + 5) once("r", splinterRemoved); }
  }
}, 150);

// ------------------------------------------------------------------ operator
$("#btn-start").onclick = () => { ctx(); cmd("start", { players: +$("#players").value }); };
$$("[data-cmd]").forEach((b) => (b.onclick = () => cmd(b.dataset.cmd)));
$$(".start-game").forEach((b) => (b.onclick = () => $("#btn-start").click()));
// Stop game: end any autopilot, then reset the game (robot stops the metronome and looks up)
$$(".stop-game").forEach((b) => (b.onclick = () => {
  $('[data-auto="off"]')?.click();
  cmd("reset");
}));
$("#btn-skip").onclick = () => cmd("skip_to", { station: $("#skip").value });
$("#speech-out").onchange = (e) => cmd("speech_output", { value: e.target.value });
$("#btn-ping").onclick = () => { $("#ping-out").textContent = "…"; cmd("ping"); };
$$("[data-say]").forEach((b) => (b.onclick = () => cmd("robot_say", { line: b.dataset.say })));
$$("[data-g]").forEach((b) => (b.onclick = () => cmd("robot_gesture", { name: b.dataset.g })));
$$("[data-look]").forEach((b) => (b.onclick = () => cmd("robot_look", { target: b.dataset.look })));
$$("[data-metro]").forEach((b) => (b.onclick = () => cmd("robot_metronome", { on: b.dataset.metro === "1" })));
$$("[data-dh]").forEach((b) => (b.onclick = () => cmd("adjust_health", { delta: +b.dataset.dh })));
$$("[data-sh]").forEach((b) => (b.onclick = () => cmd("set_health", { value: +b.dataset.sh })));

// ------------------------------------------------------------------ tabs + keys
function selectTab(name) {
  ctx();
  $$(".tab").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  $$(".tabpane").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
}
$$(".tab").forEach((t) => (t.onclick = () => selectTab(t.dataset.tab)));
document.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  const tab = $(".tab.active").dataset.tab;
  if (tab === "sensors" && e.code === "Space") { e.preventDefault(); cprPress(); }
  if (tab !== "operator") return;
  if (e.key === "s") cmd("start", { players: +$("#players").value });
  if (e.key === "p") cmd(snap && snap.paused ? "resume" : "pause");
  if (e.key === "d") cmd("mark_done");
  if (e.key === "r") cmd("rescue");
  if (e.key === "x") splinterRemoved();
  if (e.key === "a" && !e.repeat) administer(true);
});
document.addEventListener("keyup", (e) => { if (e.key === "a") administer(false); });

// ------------------------------------------------------------------ log
function addLog(r) {
  if (r.kind === "sensor" && !$("#log-sensors").checked) return;
  const div = document.createElement("div");
  div.className = "ln " + r.kind + (r.level ? " " + r.level : "");
  if (r.kind === "mic" && r.source === "robot") {   // Reachy's own mic reports
    if (r.level === "warn" || r.level === "error") { if (mic.want) { mic.issue = r.msg; micEval(); } }
    else if (r.level === "ok" && mic.issue) { mic.issue = null; micEval(); }
  }
  const clock = r.clock !== undefined ? fmtTime(r.clock) : "";
  const { t, clock: _c, kind, phase, ...rest } = r;
  div.textContent = `${clock.padStart(5)} ${(phase || "").padEnd(7)} ${kind.padEnd(9)} ${JSON.stringify(rest)}`;
  const log = $("#log");
  log.prepend(div);
  while (log.childNodes.length > 600) log.removeChild(log.lastChild);
}
$("#log-clear").onclick = () => ($("#log").innerHTML = "");


// The illustrated monitor uses the same snapshot as the operator console.
const liveMonitor = $("#live-monitor");
function updateLiveMonitor() {
  if (snap) liveMonitor.contentWindow?.renderSnapshot?.(snap, cfg);
}
liveMonitor.addEventListener("load", () => {
  const monitor = liveMonitor.contentWindow;
  if (!monitor?.attachMonitor) return;
  monitor.attachMonitor({
    resize: (height) => { liveMonitor.style.height = height + "px"; },
    pause: () => { if (snap && PLAY.includes(snap.phase)) cmd(snap.paused ? "resume" : "pause"); },
    audioEnabled: $("#beeps").checked,
    toggleAudio: () => { const el = $("#beeps"); el.checked = !el.checked; return el.checked; },
  });
  updateLiveMonitor();
});

connect();
