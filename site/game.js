"use strict";

const byId = id => document.getElementById(id);
const total = 50000;
const batchSize = 500;
const batchMs = 250;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const costumes = {
  401: "guard", 404: "lost", 418: "tea", 429: "busy", 503: "tired", Timeout: "sleepy"
};
const errors = Object.keys(costumes);
const field = byId("field");
const policy = byId("policy");
const mode = byId("mode");
const pause = byId("pause");
const automate = byId("automate");
const selected = new Set();
const holes = [];
const retiring = new Map();
let processed, suppressed, automatic, paused, introTimer, timer;
const sound = byId("sound");
let audio;

sound.addEventListener("click", () => {
  sound.ariaPressed = String(sound.ariaPressed !== "true");
  if (sound.ariaPressed === "true") bonk();
  else audio?.suspend();
});

async function bonk() {
  if (sound.ariaPressed !== "true" || !window.AudioContext) return;
  // Create the context on the first hit so playback starts with a user gesture.
  audio ??= new AudioContext();
  if (audio.state !== "running") await audio.resume();
  if (sound.ariaPressed !== "true") return;
  const tone = audio.createOscillator();
  const volume = audio.createGain();
  const now = audio.currentTime;
  tone.type = "triangle";
  tone.frequency.setValueAtTime(380, now);
  tone.frequency.exponentialRampToValueAtTime(78, now + .09);
  volume.gain.setValueAtTime(.32, now);
  volume.gain.exponentialRampToValueAtTime(.001, now + .15);
  tone.connect(volume).connect(audio.destination);
  tone.start(now);
  tone.stop(now + .15);
}

function showScore() {
  byId("requests").textContent = String(processed).padStart(5, "0");
  byId("suppressed").textContent = String(suppressed).padStart(5, "0");
  // The starting estimate is a deliberately pessimistic 6 hours and 42 minutes.
  const seconds = automatic
    ? Math.ceil(Math.ceil((total - processed) / batchSize) * batchMs / 1000)
    : Math.ceil((total - processed) / total * 402 * 60);
  byId("time").textContent = seconds >= 3600
    ? Math.floor(seconds / 3600) + "h " + Math.floor(seconds % 3600 / 60) + "m"
    : seconds + "s";
  byId("estimate").textContent = byId("time").textContent;
}

function showMole(button, code) {
  button.querySelector("img").src = "mole.svg#" + costumes[code];
  const sign = button.querySelector("span");
  sign.textContent = code;
  sign.classList.toggle("long", code === "Timeout");
  button.dataset.code = code;
  button.disabled = false;
}

function pick(items) {
  return items[Math.floor(Math.random() * items.length)];
}

function clearMole(button) {
  clearTimeout(retiring.get(button));
  retiring.delete(button);
  button.disabled = true;
  button.className = "mole";
  button.nextElementSibling.textContent = "";
}

function refill() {
  const visible = holes.filter(hole => !hole.disabled).map(hole => hole.dataset.code);
  const open = holes.filter(hole => !hole.parentElement.hidden && hole.disabled && !retiring.has(hole));
  while (visible.length < 5 && open.length) {
    const code = pick(errors.filter(error => !visible.includes(error)));
    const hole = pick(open);
    showMole(hole, code);
    visible.push(code);
    open.splice(open.indexOf(hole), 1);
  }
}

function finish() {
  clearInterval(timer);
  holes.forEach(clearMole);
  showOffer(false);
  policy.hidden = byId("hint").hidden = true;
  byId("complete").hidden = false;
  byId("status").textContent = "Finished. " + suppressed + " errors suppressed.";
  byId("replay").focus({preventScroll: true});
}

function resolve(button, whack) {
  button.disabled = true;
  button.classList.add(whack ? "hit" : "raised");
  button.nextElementSibling.textContent = whack ? "Bonk!" : "↑ Raised";
  if (whack) {
    suppressed++;
    bonk();
  }
  // The demo batches successful requests with each error in automatic mode.
  processed = Math.min(processed + (automatic ? batchSize : 1), total);
  showScore();
  if (processed === total) {
    finish();
    return;
  }
  retiring.set(button, setTimeout(() => {
    clearMole(button);
    refill();
  }, 550));
  refill();
}

function showOffer(visible) {
  clearTimeout(introTimer);
  automate.hidden = byId("manual").hidden = !visible;
  byId("hint").hidden = visible;
  // Make room for the button without covering any playable targets.
  for (const hole of holes.slice(3, 6)) {
    if (visible) clearMole(hole);
    hole.parentElement.hidden = visible;
  }
  if (visible) {
    refill();
    byId("status").textContent = "Automate the rest is now available. Or keep whacking by hand.";
  }
}

function play(button) {
  if (automatic || processed === total) return;
  const keyboard = button.matches(":focus-visible");
  resolve(button, true);
  if (processed === total) return;
  byId("status").textContent = button.dataset.code + " suppressed. " + processed + " requests processed.";
  if (processed === 1) {
    introTimer = setTimeout(() => showOffer(true), 2500);
    // Let untapped errors escape, without moving a keyboard user's target.
    timer = setInterval(() => {
      if (document.hidden || reducedMotion.matches || field.matches(":focus-within")) return;
      const candidates = holes.filter(hole => !hole.disabled && !hole.matches(":hover"));
      if (candidates.length) resolve(pick(candidates), false);
    }, 1700);
  }
  if (suppressed === 3 && automate.hidden) showOffer(true);
  if (keyboard) {
    const next = automate.hidden ? holes.find(hole => !hole.disabled) : automate;
    next?.focus({preventScroll: true});
  }
}

for (let index = 0; index < 9; index++) {
  const burrow = byId("burrow").content.cloneNode(true);
  const button = burrow.querySelector("button");
  button.addEventListener("click", () => play(button));
  holes.push(button);
  field.insertBefore(burrow, automate);
}

function reset() {
  clearInterval(timer);
  showOffer(false);
  processed = suppressed = 0;
  automatic = paused = false;
  mode.value = "suppress";
  loadPreset();
  field.inert = false;
  field.classList.remove("auto");
  policy.hidden = byId("complete").hidden = true;
  byId("status").textContent = "";
  holes.forEach(clearMole);
  const initial = ["404", null, "503", null, "401", null, "429", null, "418"];
  initial.forEach((code, index) => {
    if (code) showMole(holes[index], code);
  });
  showScore();
}

function updatePolicy() {
  const codes = [...selected].sort().join(", ");
  byId("python").textContent = mode.value === "suppress"
    ? codes ? "ErrorPolicy.raise_all_except(" + codes + ")" : "ErrorPolicy.default()"
    : "ErrorPolicy(raise_for_status=(" + codes + (selected.size === 1 ? "," : "") + "))";
  byId("explanation").textContent = mode.value === "suppress"
    ? "Other errors, including timeouts, are raised."
    : "Other errors, including timeouts, are suppressed.";
  for (const button of byId("codes").children) {
    button.ariaPressed = String(selected.has(button.textContent));
  }
}

function loadPreset() {
  selected.clear();
  const defaults = mode.value === "suppress" ? ["404", "503"] : ["401", "429"];
  defaults.forEach(code => selected.add(code));
  updatePolicy();
}
mode.addEventListener("change", loadPreset);

for (const code of errors.filter(code => code !== "Timeout")) {
  const button = document.createElement("button");
  button.textContent = code;
  button.addEventListener("click", () => {
    if (selected.has(code)) selected.delete(code);
    else selected.add(code);
    updatePolicy();
  });
  byId("codes").append(button);
}

function runPolicy() {
  clearInterval(timer);
  showOffer(false);
  automatic = true;
  paused = false;
  field.inert = true;
  field.classList.add("auto");
  byId("hint").hidden = byId("complete").hidden = true;
  policy.hidden = false;
  pause.textContent = "Pause";
  pause.focus({preventScroll: true});
  byId("status").textContent = "Automatic mode. Change the policy to choose which errors to suppress.";
  holes.filter(hole => hole.disabled).forEach(clearMole);
  refill();
  showScore();
  const queue = holes.filter(hole => !hole.disabled);
  timer = setInterval(() => {
    if (paused || document.hidden) return;
    const next = queue.shift();
    // A timeout has no HTTP status code, so it never matches the selection.
    const matches = selected.has(next.dataset.code);
    resolve(next, mode.value === "suppress" ? matches : !matches);
    if (processed < total) {
      queue.push(holes.find(hole => !hole.disabled && !queue.includes(hole)));
    }
  }, batchMs);
}

pause.addEventListener("click", () => {
  paused = !paused;
  pause.textContent = paused ? "Resume" : "Pause";
});
byId("reset").addEventListener("click", reset);
automate.addEventListener("click", runPolicy);
byId("replay").addEventListener("click", () => {
  processed = suppressed = 0;
  runPolicy();
});
reset();

// With JavaScript disabled, all three README examples remain visible.
const tabs = document.querySelectorAll(".tabs button");
const examples = document.querySelectorAll(".example");
tabs.forEach((tab, index) => {
  examples[index].hidden = index !== 0;
  tab.addEventListener("click", () => {
    tabs.forEach((button, i) => {
      button.ariaPressed = String(i === index);
      examples[i].hidden = i !== index;
    });
  });
});

for (const block of document.querySelectorAll(".terminal div, .example")) {
  const button = document.createElement("button");
  button.className = "copy";
  button.setAttribute("aria-label", "Copy code");
  const icon = '<svg aria-hidden="true"><use href="#copy"/></svg>';
  button.innerHTML = icon;
  button.addEventListener("click", async () => {
    const code = block.querySelector(":scope > code, pre code");
    try {
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied!";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      button.textContent = "Selected";
    }
    setTimeout(() => { button.innerHTML = icon; }, 1600);
  });
  block.append(button);
}
