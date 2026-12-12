"use strict";

const byId = (id) => document.getElementById(id);
const show = (id, value) => { byId(id).textContent = value; };
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const degrees = (value) => value == null ? "—" : Math.round(value) + "°";
const app = document.querySelector(".app");
const pause = byId("pause");
const audio = byId("audioButton");
const segments = byId("bloodSegments");
for (let i = 0; i < 50; i++) {
  const segment = document.createElement("i");
  segment.className = "blood-segment";
  segments.append(segment);
}

function renderBlood(patient) {
  const total = patient.blood_total || 1000;
  const remaining = patient.blood_remaining ?? total;
  const pressure = patient.pressure_pct ?? 0;
  show("bloodNumber", patient.blood_lost ?? 0);
  show("bloodRemaining", remaining + " mL left");
  show("bloodStatus", patient.bleeding_controlled ? "Bleeding controlled" :
    patient.bleed_rate > 0 ? `Active loss · −${patient.bleed_rate} mL/s` : "No active loss");
  show("pressureNumber", pressure);
  show("pressureStatus", {
    full: "Pressure on", partial: "Partial pressure", none: "No pressure",
  }[patient.bleed_state] || "No pressure");
  byId("pressureRing").style.background = `conic-gradient(#42a6f4 ${pressure * 3.6}deg, #e5eef7 0deg)`;
  [...segments.children].forEach((segment, index) => {
    segment.style.opacity = index < Math.ceil(remaining / total * segments.children.length) ? "1" : ".045";
  });
  document.querySelectorAll(".blood .scale span").forEach((label, index) => {
    label.textContent = index === 5 ? "0 mL" : Math.round(total * (5 - index) / 5).toLocaleString();
  });
}

function renderCpr(ages, config) {
  const intervals = ages.slice(1).map((age, i) => ages[i] - age).filter((gap) => gap > .15 && gap < 3).slice(-6);
  const rate = intervals.length && ages[ages.length - 1] < (config?.ui?.cpr_idle_s ?? 2.5)
    ? 60 * intervals.length / intervals.reduce((sum, gap) => sum + gap, 0) : 0;
  const limits = config?.challenges?.cpr;
  const low = limits ? 60 / limits.good_interval_max_s : 100;
  const high = limits ? 60 / limits.good_interval_min_s : 120;
  const margin = config?.ui?.cpr_okay_margin_bpm ?? 20;
  const good = rate >= low && rate <= high;
  const okay = rate >= low - margin && rate <= high + margin;
  show("rateNumber", Math.round(rate));
  show("cprStatus", rate ? good ? "Good pace" : okay ? "Okay pace" : "Critical pace" : "No compressions");
  show("paceHint", !rate ? "Waiting for input" : good ? "Steady rhythm" : rate < low ? "Increase pace" : "Reduce pace");
  byId("cprStatus").style.color = good ? "#269c67" : okay ? "#bc852b" : "#df525a";
  byId("paceMarker").style.left = (good ? 83 : okay ? 49 : 15) + "%";
  byId("heartPulse").style.setProperty("--beat", (rate ? 60 / rate : 1) + "s");
  byId("paceWave").style.setProperty("--speed", (rate ? 220 / rate : 5) + "s");
  byId("heartPulse").classList.toggle("paused", !rate);
  byId("paceWave").classList.toggle("paused", !rate);
}

function renderEpi(epi, treated) {
  const x = clamp(epi.x ?? epi.angle ?? 0, -70, 70);
  const y = clamp(epi.y ?? 0, -60, 60);
  const target = epi.target || 5;
  const held = treated ? target : clamp(epi.held ?? 0, 0, target);
  show("xRead", degrees(epi.x));
  show("yRead", degrees(epi.y));
  show("angleNumber", epi.angle == null ? "—" : degrees(clamp(90 - Math.abs(epi.angle), 0, 90)));
  show("epiStatus", treated ? "Dose given" : !(epi.contact ?? epi.pressed) ? "No contact" :
    epi.straight ? "Aligned" : "Adjust tilt");
  byId("pen").style.transform = `translate(${y * .13}px,0) rotate(${x}deg) skewX(${y * .22}deg)`;
  show("holdRead", Number(held.toFixed(1)));
  byId("holdBar").querySelector("small").textContent = ` / ${target} s`;
  byId("holdBar").setAttribute("aria-valuemax", target);
  byId("holdBar").setAttribute("aria-valuenow", held);
  byId("holdRing").style.strokeDashoffset = 201 * (1 - held / target);
}

window.renderSnapshot = (snapshot, config) => {
  const patient = snapshot.patient || {};
  const stations = snapshot.station_display || {};
  const health = Math.round(snapshot.health);
  const seconds = Math.max(0, Math.ceil(snapshot.time_left));
  show("clock", `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`);
  document.querySelector(".level").textContent = "Level " + snapshot.level;
  show("points", snapshot.points);
  show("healthNumber", health);
  byId("healthFill").style.width = clamp(snapshot.health, 0, 100) + "%";
  byId("healthBar").setAttribute("aria-valuenow", health);
  document.body.classList.toggle("paused", snapshot.paused);
  pause.disabled = !["INTRO", "PRACTICE", "STORY", "ACTIVE"].includes(snapshot.phase);
  renderStory(snapshot);
  pause.textContent = snapshot.paused ? "▶" : "Ⅱ";
  pause.setAttribute("aria-pressed", String(snapshot.paused));
  pause.setAttribute("aria-label", snapshot.paused ? "Resume game" : "Pause game");

  renderBlood(patient);
  const fluid = patient.fluid_level ?? stations.fluids?.level ?? 0;
  // target zone = the fluids station's green zone (config challenges.fluids.green_min / green_max)
  const fl = config?.challenges?.fluids || {};
  const min = fl.green_min ?? 55, max = fl.green_max ?? 75;
  show("fluidNumber", Math.round(fluid));
  byId("fluidFill").style.height = fluid + "%";
  byId("fluidMin").style.bottom = min + "%";
  byId("fluidMax").style.bottom = max + "%";
  byId("fluidMin").firstChild.textContent = `MIN ${min}%`;
  byId("fluidMax").firstChild.textContent = `MAX ${max}%`;
  byId("fluidBand").style.bottom = min + "%";
  byId("fluidBand").style.height = (max - min) + "%";
  document.querySelector(".iv").setAttribute("aria-label", `Fluid bag, target ${min} to ${max} percent`);
  const hydrated = snapshot.story?.enabled && snapshot.phase === "ACTIVE" && !(snapshot.conditions || []).includes("fluids");
  const zone = fluid < min ? "low" : fluid > max ? "high" : "ok";
  show("fluidStatus", hydrated ? "Hydration normal" : { low: "Below minimum", ok: "In target range", high: "Above maximum" }[zone]);
  byId("fluidStatus").style.background = hydrated || zone === "ok" ? "#e0f5ed" : zone === "high" ? "#ffe6e8" : "#fff0e4";
  byId("fluidStatus").style.color = hydrated || zone === "ok" ? "#228552" : zone === "high" ? "#c0392b" : "#a36c25";
  show("flowStatus", patient.fluid_flow ? "Flow detected" : "No flow");

  renderCpr(patient.cpr_presses_ago || [], config);
  renderEpi(stations.epipen || {}, snapshot.completed.includes("epipen"));
  const removed = patient.splinter_present === false || snapshot.completed.includes("splinter");
  const noSplinter = snapshot.story?.enabled && snapshot.phase === "ACTIVE" && !(snapshot.conditions || []).includes("splinter");
  show("splinterStatus", noSplinter ? "None found" : removed ? "Removed" : "Detected");
  byId("splinterStatus").className = "pill " + (noSplinter ? "blue" : removed ? "green" : "red");
  byId("splinterVisual").classList.toggle("removed", removed);
  show("liveHr", snapshot.vitals?.hr || "—");
  show("liveSpo2", snapshot.vitals?.spo2 || "—");
  show("liveBp", snapshot.vitals?.hr ? snapshot.vitals.bp : "—");

  const perLevel = snapshot.points_per_level || 400;
  const xp = snapshot.points % perLevel;
  show("xpNumber", xp);
  byId("xpNumber").parentElement.lastChild.textContent = ` / ${perLevel} XP`;
  byId("xpBar").setAttribute("aria-valuemax", perLevel);
  byId("xpBar").setAttribute("aria-valuenow", xp);
  byId("xpFill").style.width = 100 * xp / perLevel + "%";
  show("xpCaption", `${perLevel - xp} XP to next milestone`);
  show("tokenCount", snapshot.tokens);
  const nTok = (snapshot.conditions || []).length || 5;
  byId("tokenCount").parentElement.lastChild.textContent = ` / ${nTok} tokens`;
  document.querySelectorAll(".token").forEach((token, index) => { token.style.display = index < nTok ? "" : "none"; });
  document.querySelectorAll(".token").forEach((token, index) => token.classList.toggle("earned", index < snapshot.tokens));
  document.querySelector(".badge").classList.toggle("locked", !snapshot.badges.includes("first_response"));
  byId("steadyBadge").classList.toggle("locked", !snapshot.badges.includes("steady_hands"));
  app.style.visibility = "";
};

// ------------------------------------------------------------------ story mode (patient Alex)
const CARD = { cpr: ".card.cpr", wound: ".card.blood", fluids: ".card.fluid", epipen: ".card.epi", splinter: ".card.splinter" };
const NAMES = { cpr: "CPR", wound: "Wound care", fluids: "Fluids", epipen: "EpiPen", splinter: "Splinter removal" };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

function setTag(card, cls, text) {
  let tag = card.querySelector(":scope > .tag");
  if (!text) { tag?.remove(); return; }
  if (!tag) { tag = document.createElement("span"); card.append(tag); }
  tag.className = "tag " + cls; tag.textContent = text;
}

function renderStory(s) {
  const story = s.story || {};
  const panel = byId("alex");
  panel.hidden = !story.enabled;
  show("patientName", story.patient || "Alex");
  show("patientAge", story.patient_age || 13);
  if (!story.enabled) return;
  const phase = s.phase, sc = story.scenarios || [], done = s.completed || [];
  const practiceDone = story.practice_done || [];
  const left = sc.filter((x) => !done.includes(x.station)).length;
  const label = {
    IDLE: ["Waiting to start", ""],
    INTRO: ["Dr. H3-A1TH is introducing the game", ""],
    PRACTICE: [story.practice_station
      ? `Practice: ${NAMES[story.practice_station]}` + (story.practice_left != null ? ` · ${Math.ceil(story.practice_left)}s to try` : " · listen")
      : "Practice round", "practice"],
    STORY: ["Listen to Alex's story", "story"],
    ACTIVE: [left ? `${left} of ${sc.length} problems still need treatment` : "All problems treated!", left ? "active" : "done"],
    DEBRIEF: s.question_time ? ["Question time: say “Hey H3”, then your question", "story"]
      : ["Dr. H3-A1TH is explaining what happened", "done"],
    END: [s.outcome === "win" ? "Alex is stable" : "Game over", "done"],
  }[phase] || [phase, ""];
  show("alexPhase", label[0]);
  byId("alexPhase").className = "alex-phase " + label[1];
  byId("alexSay").innerHTML = s.subtitle && phase !== "IDLE" ? `<b>Dr. H3-A1TH:</b> ${esc(s.subtitle)}` : "";
  // Alex's three problems: symptoms only; the station is shown once treated (or in the review)
  const show3 = ["STORY", "ACTIVE", "DEBRIEF", "END"].includes(phase) ? sc : [];
  const review = phase === "DEBRIEF" || phase === "END";
  byId("alexList").innerHTML = show3.map((x, i) => {
    const treated = done.includes(x.station);
    const working = !treated && phase === "ACTIVE" && s.station === x.station;
    const state = treated ? `Treated · ${NAMES[x.station]} ✓` : working ? "Being treated"
      : review ? `Needed ${NAMES[x.station]}` : "Needs treatment";
    return `<div class="problem ${treated ? "treated" : working ? "working" : ""}"><div class="num"><span>Problem ${i + 1}</span><span class="state">${state}</span></div>${esc(x.story)}</div>`;
  }).join("");
  // station cards follow the live state
  for (const [k, sel] of Object.entries(CARD)) {
    const card = document.querySelector(sel);
    if (!card) continue;
    const practicing = phase === "PRACTICE" && story.practice_station === k;
    const practiced = phase === "PRACTICE" && practiceDone.includes(k);
    const treated = phase === "ACTIVE" && done.includes(k);
    const working = phase === "ACTIVE" && s.station === k && !done.includes(k) && (s.conditions || []).includes(k);
    card.classList.toggle("practice-now", practicing && !practiced);
    card.classList.toggle("practice-ok", practiced);
    card.classList.toggle("treated-now", treated);
    card.classList.toggle("working-now", working);
    setTag(card, practiced || treated ? "ok" : practicing ? "practice" : working ? "work" : "",
      practiced ? "Practiced ✓" : treated ? "Treated ✓" : practicing ? "Practice now" : working ? "Treating" : "");
  }
}

window.attachMonitor = ({ resize, pause: togglePause, audioEnabled, toggleAudio }) => {
  const setAudio = (enabled) => {
    audio.setAttribute("aria-pressed", String(enabled));
    audio.setAttribute("aria-label", enabled ? "Mute monitor beeps" : "Enable monitor beeps");
    byId("soundSlash").style.display = enabled ? "none" : "";
  };
  setAudio(audioEnabled);
  pause.onclick = togglePause;
  audio.onclick = () => setAudio(toggleAudio());
  byId("hintButton").onclick = () => {
    const hint = byId("hintBox");
    hint.hidden = !hint.hidden;
    byId("hintButton").setAttribute("aria-expanded", String(!hint.hidden));
  };
  new ResizeObserver(() => {
    if (app.offsetHeight) resize(app.offsetHeight);
  }).observe(app);
};
