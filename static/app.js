// ── SOLO PLAY — app.js ───────────────────────────────────────────────────────
const GRADE_COLORS_APP = {
  S: "#f4a261",
  A: "#2a9d8f",
  B: "#457b9d",
  C: "#e9c46a",
  D: "#e76f51",
  F: "#c1121f",
};
const RTL_LANGS = ["ar"];

let lang = localStorage.getItem("talklike_lang") || "en";
let round = 1;
let currentPersona = null; // { concept, label, emoji, lang }
let seenConcepts = []; // avoid repeats within a session
let sessionScore = 0;
let sessionHighScore = localStorage.getItem("talklike_highScore") || 0;

// ── BOOT ─────────────────────────────────────────────────────────────────────
document.getElementById("langSelect").value = lang;
applyLang();
initializeScores();
loadPersona().catch((e) => {
  console.error("Failed to load persona:", e);
  safeSet("personaName", "textContent", "Error loading");
});
onAuthStateChanged((user) => renderAuthNav(user));

// ── LANG ─────────────────────────────────────────────────────────────────────
function setLang(l) {
  lang = l;
  localStorage.setItem("talklike_lang", l);
  applyLang();
  // Re-fetch current persona in new language
  if (currentPersona) {
    reloadCurrentPersona().catch((e) => {
      console.error("Failed to reload persona in new language:", e);
      safeSet("personaName", "textContent", "Error loading");
    });
  }
}

function t(key) {
  return (TRANSLATIONS[lang] || TRANSLATIONS["en"])[key] || key;
}

function applyLang() {
  const T = TRANSLATIONS[lang] || TRANSLATIONS["en"];
  document.documentElement.lang = lang;
  document.documentElement.dir = RTL_LANGS.includes(lang) ? "rtl" : "ltr";

  safeSet("userInput", "placeholder", T.inputPlaceholder);
  safeSet("sendBtn", "textContent", T.sendBtn);
  safeSet("nextBtn", "textContent", T.nextBtn);
  safeSet("judgingText", "textContent", T.judging);
  safeSet("lblVocab", "textContent", T.vocabulary);
  safeSet("lblTone", "textContent", T.tone);
  safeSet("lblAuth", "textContent", T.authenticity);
  safeSet("lblCreat", "textContent", T.creativity);
  safeSet("footerText", "textContent", T.footer);
  safeSet("footerLink", "textContent", T.footerLink);
  safeSet("talkLikePrefix", "textContent", T.talkLikePrefix);
  safeSet("subtitleLabel", "textContent", T.subtitle || T.talkLikePrefix);
  safeSet("lblBreakdown", "textContent", "Breakdown");
  safeSet("lblScore", "textContent", T.currentScore || "Score");
  safeSet("lblHighScore", "textContent", T.highScore || "High");

  updateRoundBadge();
  updateCharHint();
}

function safeSet(id, prop, val) {
  const el = document.getElementById(id);
  if (el && val !== undefined) el[prop] = val;
}

function updateRoundBadge() {
  const T = TRANSLATIONS[lang] || TRANSLATIONS["en"];
  safeSet("roundBadge", "textContent", `${T.round} ${round}`);
}

function initializeScores() {
  updateScoreDisplay();
}

function updateScoreDisplay() {
  safeSet("scoreCount", "textContent", sessionScore);
  safeSet("highScoreCount", "textContent", sessionHighScore);
}

// ── PERSONA ───────────────────────────────────────────────────────────────────
async function loadPersona() {
  // Show loading state in card
  safeSet("personaEmoji", "textContent", "⏳");
  safeSet("personaName", "textContent", "...");

  try {
    const excludeParam = seenConcepts.join(",");
    const url = `/api/persona?lang=${encodeURIComponent(lang)}&exclude=${encodeURIComponent(excludeParam)}`;
    console.log("Fetching persona from:", url);

    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    const data = await res.json();
    console.log("Persona loaded:", data);

    currentPersona = data;
    seenConcepts.push(data.concept);
    // Keep list from growing forever (keep last 20)
    if (seenConcepts.length > 20) seenConcepts = seenConcepts.slice(-20);

    renderPersona(data);
  } catch (e) {
    console.error("Error loading persona:", e);
    safeSet("personaName", "textContent", "Error loading");
  }
}

async function reloadCurrentPersona() {
  if (!currentPersona) return;
  safeSet("personaEmoji", "textContent", "⏳");
  safeSet("personaName", "textContent", "...");

  try {
    const url = `/api/persona/concept/${encodeURIComponent(currentPersona.concept)}?lang=${encodeURIComponent(lang)}`;
    console.log("Reloading persona from:", url);

    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);

    const data = await res.json();
    console.log("Persona reloaded:", data);

    currentPersona = data;
    renderPersona(data);
  } catch (e) {
    console.error("Error reloading persona:", e);
    safeSet("personaName", "textContent", "Error loading");
  }
}

function renderPersona(p) {
  const T = TRANSLATIONS[lang] || TRANSLATIONS["en"];
  safeSet("personaEmoji", "textContent", p.emoji);
  safeSet("personaName", "textContent", p.label);
  safeSet("talkLikePrefix", "textContent", T.talkLikePrefix);
}

// ── INPUT ─────────────────────────────────────────────────────────────────────
function onInput() {
  updateCharHint();
  const len = document.getElementById("userInput").value.trim().length;
  document.getElementById("sendBtn").disabled = len < 10;
}

function updateCharHint() {
  const T = TRANSLATIONS[lang] || TRANSLATIONS["en"];
  const el = document.getElementById("charHint");
  const len = (document.getElementById("userInput")?.value || "").trim().length;
  if (!el) return;
  if (len < 10) {
    el.textContent = T.minChars;
    el.className = "char-hint warn";
  } else {
    el.textContent = "⌘↵ to submit";
    el.className = "char-hint";
  }
}

function onKeyDown(e) {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) doSubmit();
}

// ── SUBMIT ────────────────────────────────────────────────────────────────────
async function doSubmit() {
  const text = document.getElementById("userInput").value.trim();
  if (text.length < 10 || !currentPersona) return;

  document.getElementById("inputArea").style.display = "none";
  document.getElementById("resultCard").classList.remove("active");
  document.getElementById("loading").classList.add("active");

  try {
    const res = await fetch("/api/score", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        persona_label: currentPersona.label,
        concept: currentPersona.concept,
        user_text: text,
        lang,
      }),
    });
    const data = await res.json();
    showResult(data);

    // Save to Firestore if logged in
    const user = getCurrentUser();
    if (user) saveScore(user, data.score);
  } catch (e) {
    alert("Error scoring. Please try again.");
    document.getElementById("inputArea").style.display = "flex";
    document.getElementById("loading").classList.remove("active");
  }
}

// ── RESULT ────────────────────────────────────────────────────────────────────
function showResult(data) {
  const T = TRANSLATIONS[lang] || TRANSLATIONS["en"];
  document.getElementById("loading").classList.remove("active");

  // Update session score
  sessionScore += data.score;

  // Check for high score
  const isNewHighScore = data.score > sessionHighScore;
  if (isNewHighScore) {
    sessionHighScore = data.score;
    localStorage.setItem("talklike_highScore", sessionHighScore);
  }

  const color = GRADE_COLORS_APP[data.grade] || "#222";
  const gradeBox = document.getElementById("gradeBox");
  gradeBox.style.borderColor = color;
  gradeBox.style.background = color + "18";

  safeSet("gradeLetter", "textContent", data.grade);
  document.getElementById("gradeLetter").style.color = color;
  safeSet("gradeWord", "textContent", T.grades?.[data.grade] || "");
  document.getElementById("scoreNumber").innerHTML =
    `${data.score}<span>/100</span>`;
  safeSet("verdictText", "textContent", `"${data.verdict}"`);

  setTimeout(() => {
    setBar("barVocab", "valVocab", data.breakdown.vocabulary);
    setBar("barTone", "valTone", data.breakdown.tone);
    setBar("barAuth", "valAuth", data.breakdown.authenticity);
    setBar("barCreat", "valCreat", data.breakdown.creativity);
  }, 80);

  document.getElementById("resultCard").classList.add("active");

  // Animate score update
  updateScoreDisplay();
  const scoreCountEl = document.getElementById("scoreCount");
  const highScoreEl = document.getElementById("highScoreCount");

  if (scoreCountEl) {
    scoreCountEl.style.animation = "none";
    setTimeout(() => {
      scoreCountEl.style.animation = "bounce 0.5s ease-out";
    }, 10);
  }

  if (isNewHighScore && highScoreEl) {
    highScoreEl.style.animation = "none";
    setTimeout(() => {
      highScoreEl.classList.add("pulse");
      highScoreEl.style.animation = "bounce 0.6s ease-out";
      setTimeout(() => {
        highScoreEl.classList.remove("pulse");
      }, 600);
    }, 10);
  }
}

function setBar(barId, valId, value) {
  const bar = document.getElementById(barId);
  const val = document.getElementById(valId);
  if (bar) bar.style.width = value + "%";
  if (val) val.textContent = value;
}

// ── NEXT ──────────────────────────────────────────────────────────────────────
function skipPersona() {
  // Skip to next persona without incrementing round
  document.getElementById("userInput").value = "";
  document.getElementById("sendBtn").disabled = true;
  const hint = document.getElementById("charHint");
  if (hint) hint.textContent = "";

  loadPersona().catch((e) => {
    console.error("Failed to skip persona:", e);
    safeSet("personaName", "textContent", "Error loading");
  });
}

function nextPersona() {
  round++;
  updateRoundBadge();

  document.getElementById("userInput").value = "";
  document.getElementById("sendBtn").disabled = true;
  document.getElementById("resultCard").classList.remove("active");
  const hint = document.getElementById("charHint");
  if (hint) hint.textContent = "";

  ["barVocab", "barTone", "barAuth", "barCreat"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.style.width = "0%";
  });

  document.getElementById("inputArea").style.display = "flex";
  document.getElementById("userInput").focus();
  loadPersona();
}

// ── SAVE SCORE ────────────────────────────────────────────────────────────────
async function saveScore(user, score) {
  try {
    const existing = (await firestoreGet("users", user.uid)) || {};
    await firestoreSet("users", user.uid, {
      ...existing,
      uid: user.uid,
      username: user.displayName || "Player",
      totalScore: (existing.totalScore || 0) + score,
      soloRounds: (existing.soloRounds || 0) + 1,
      bestScore: Math.max(existing.bestScore || 0, score),
      updatedAt: Date.now(),
    });
  } catch (e) {
    /* silent fail */
  }
}
