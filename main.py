"""
PersonaDuel — production-ready backend
Single-file FastAPI app. All config via environment variables.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import time
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

load_dotenv()

# ── LOGGING ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
log = logging.getLogger("personaduel")

# ── SETTINGS ──────────────────────────────────────────────────────────────────
class Settings:
    GROQ_API_KEY: str        = os.environ["GROQ_API_KEY"]
    GROQ_MODEL: str          = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    GROQ_TIMEOUT: float      = float(os.getenv("GROQ_TIMEOUT", "20"))
    GROQ_MAX_RETRIES: int    = int(os.getenv("GROQ_MAX_RETRIES", "3"))

    FIREBASE_API_KEY: str             = os.getenv("FIREBASE_API_KEY", "")
    FIREBASE_AUTH_DOMAIN: str         = os.getenv("FIREBASE_AUTH_DOMAIN", "")
    FIREBASE_PROJECT_ID: str          = os.getenv("FIREBASE_PROJECT_ID", "")
    FIREBASE_STORAGE_BUCKET: str      = os.getenv("FIREBASE_STORAGE_BUCKET", "")
    FIREBASE_MESSAGING_SENDER_ID: str = os.getenv("FIREBASE_MESSAGING_SENDER_ID", "")
    FIREBASE_APP_ID: str              = os.getenv("FIREBASE_APP_ID", "")

    PERSONA_CONCEPT_CACHE_TTL: int    = int(os.getenv("PERSONA_CONCEPT_CACHE_TTL", "3600"))
    RATE_LIMIT_SCORE_PER_MIN: int     = int(os.getenv("RATE_LIMIT_SCORE_PER_MIN", "20"))
    CORS_ORIGINS: list[str]           = os.getenv("CORS_ORIGINS", "*").split(",")
    ENV: str                          = os.getenv("ENV", "production")

cfg = Settings()

# ── GROQ CLIENT (async httpx) ──────────────────────────────────────────────────
_groq_client: Optional[httpx.AsyncClient] = None

def groq_client() -> httpx.AsyncClient:
    global _groq_client
    if _groq_client is None or _groq_client.is_closed:
        _groq_client = httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1",
            headers={
                "Authorization": f"Bearer {cfg.GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            timeout=cfg.GROQ_TIMEOUT,
        )
    return _groq_client


async def groq_chat(
    system: str,
    user: str,
    temperature: float = 0.8,
    max_tokens: int = 400,
) -> str:
    """Call Groq with retry / back-off. Returns raw content string."""
    payload = {
        "model": cfg.GROQ_MODEL,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",   "content": user},
        ],
    }
    for attempt in range(1, cfg.GROQ_MAX_RETRIES + 1):
        try:
            r = await groq_client().post("/chat/completions", json=payload)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]
            return content.strip()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                wait = 2 ** attempt
                log.warning("Groq rate-limited, retry %d/%d in %ds", attempt, cfg.GROQ_MAX_RETRIES, wait)
                await asyncio.sleep(wait)
            else:
                log.error("Groq HTTP error %s: %s", exc.response.status_code, exc.response.text)
                raise HTTPException(502, "AI service error") from exc
        except httpx.RequestError as exc:
            log.error("Groq request error: %s", exc)
            if attempt == cfg.GROQ_MAX_RETRIES:
                raise HTTPException(503, "AI service unreachable") from exc
            await asyncio.sleep(2 ** attempt)
    raise HTTPException(502, "AI service failed after retries")


def clean_json(raw: str) -> str:
    """Strip markdown fences Groq sometimes wraps around JSON."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    return raw.strip()


async def groq_json(system: str, user: str, **kw) -> dict:
    raw = await groq_chat(system, user, **kw)
    try:
        return json.loads(clean_json(raw))
    except json.JSONDecodeError as exc:
        log.error("JSON parse failure. Raw: %s", raw)
        raise HTTPException(502, "Malformed AI response") from exc

# ── SEED CONCEPTS (fallback / warm-start pool) ────────────────────────────────
_CONCEPTS_BY_CATEGORY: dict[str, list[str]] = {

    # ── Global icons ──────────────────────────────────────────────────────────
    "icon": [
        "Socrates", "Shakespeare", "Napoleon", "Cleopatra", "Isaac Newton",
        "Albert Einstein", "Leonardo da Vinci", "Julius Caesar", "Mozart",
        "Elon Musk", "Donald Trump", "Gordon Ramsay", "David Attenborough",
        "Kanye West", "Cristiano Ronaldo", "Beyoncé", "Morgan Freeman",
        "Arnold Schwarzenegger", "Gims", "Booba", "Barack Obama", "Steve Jobs",
        "Oprah Winfrey", "Eminem", "Bob Marley", "Bruce Lee", "Michael Jordan",
        "Snoop Dogg", "Taylor Swift", "Mahatma Gandhi", "Nelson Mandela",
        "Marilyn Monroe", "Elvis Presley", "Muhammad Ali", "Freddie Mercury",
        "Walt Disney", "Stephen Hawking", "Nikola Tesla", "Karl Marx",
        "Sigmund Freud", "Charles Darwin", "Winston Churchill", "Abraham Lincoln",
        "Vladimir Putin", "Lionel Messi", "LeBron James", "Serena Williams",
        "Usain Bolt", "Rihanna", "Drake", "Adele", "Lady Gaga", "Shakira",
        "Bad Bunny", "Jackie Chan", "Keanu Reeves", "Will Smith",
        "Dwayne Johnson", "Mark Zuckerberg", "Jeff Bezos", "Bill Gates",
        "Darth Vader", "Sherlock Holmes", "James Bond",
    ],

    # ── Everyday character types ──────────────────────────────────────────────
    "type": [
        "Angry Dad", "Cool Grandma", "Nervous Kid", "Strict Teacher",
        "Lazy Boss", "Overexcited Tourist", "Grumpy Doctor", "Proud Mom",
        "Spoiled Teenager", "Sleepy Student", "Nosy Neighbor", "Cheap Uncle",
        "Drama Queen", "Gym Addict", "Food Lover", "Scared Baby", "Rich Snob",
        "Wise Elder", "Clueless Tourist", "Conspiracy Theorist",
        "Overprotective Parent", "Party Animal", "Control Freak",
        "Eternal Optimist", "Professional Complainer", "Oversharing Stranger",
        "Reckless Driver", "Romantic Teenager", "Helicopter Parent",
        "Competitive Sibling", "Know-It-All Friend", "Forgetful Grandpa",
        "Shy New Student", "Gossiping Aunt", "Stingy Roommate",
        "Obsessed Fan", "Late Person", "Morning Person", "Night Owl",
        "Rule Follower", "Rule Breaker", "Picky Eater", "Messy Roommate",
        "Clean Freak", "Workaholic", "Couch Potato", "Social Butterfly",
        "Sore Loser", "Gracious Winner", "Overly Helpful Stranger",
        "Fake Nice Person", "Secretly Broke Person",
    ],

    # ── Emotional states ──────────────────────────────────────────────────────
    "emotion": [
        "Completely Heartbroken", "Irrationally Angry", "Deeply In Love",
        "Absolutely Terrified", "Uncontrollably Laughing", "Dangerously Bored",
        "Wildly Excited", "Painfully Shy", "Overwhelmingly Proud",
        "Hopelessly Sad", "Suspiciously Happy", "Suddenly Panicking",
        "Quietly Furious", "Totally Clueless", "Extremely Jealous",
        "Deeply Offended", "Pleasantly Surprised", "Mildly Annoyed",
        "Catastrophically Stressed", "Ridiculously Confident",
        "Desperately Lonely", "Inexplicably Cheerful", "Barely Awake",
        "Mortally Embarrassed", "Unreasonably Optimistic", "Quietly Devastated",
        "Aggressively Cheerful", "Silently Judging Everyone",
        "Pretending To Be Fine", "Just Received Bad News",
    ],

    # ── Jobs & professions ────────────────────────────────────────────────────
    "job": [
        "Tired Nurse", "Corrupt Politician", "Bored Security Guard",
        "Panicking Chef", "Lazy Plumber", "Overworked Teacher",
        "Arrogant Surgeon", "Chatty Taxi Driver", "Strict Police Officer",
        "Burned-Out Lawyer", "Rookie Firefighter", "Sleepy Pharmacist",
        "Gossiping Hairdresser", "Nervous Pilot", "Grumpy Mechanic",
        "Cheerful Cleaner", "Clueless Intern", "Impatient Cashier",
        "Distracted Architect", "Paranoid Accountant", "Flirty Waiter",
        "Dramatic Actor", "Competitive Athlete", "Dishonest Car Salesman",
        "Underpaid Journalist", "Overwhelmed Social Worker",
        "Philosophical Garbage Collector", "Power-Tripping Manager",
        "Daydreaming Engineer", "Pessimistic Financial Advisor",
        "Overpromising Real Estate Agent", "Burnt-Out Therapist",
        "Angry Football Coach", "First-Day Surgeon", "Retired Spy",
        "Underpaid Professor", "Shady Used-Car Dealer", "Nervous Comedian",
        "Rude Sommelier", "Lost Tour Guide",
    ],

    # ── Country citizens (playful national stereotypes) ───────────────────────
    "country": [
        "Typical French Person", "Stereotypical American", "Proud Brazilian",
        "Polite Canadian", "Passionate Italian", "Serious German",
        "Cheerful Mexican", "Reserved British Person", "Chaotic Nigerian",
        "Chill Australian", "Romantic Spaniard", "Hardworking Japanese Person",
        "Friendly Ivorian", "Energetic Senegalese", "Laidback Jamaican",
        "Dramatic Greek", "Wise Indian Elder", "Loud New Yorker",
        "Philosophical Russian", "Welcoming Moroccan", "Stubborn Parisian",
        "Tech-Obsessed South Korean", "Proud Argentine", "Gentle New Zealander",
        "Festive Congolese", "Stoic Swede", "Warm Egyptian",
        "Intense Portuguese", "Cheeky Irishman", "Proud Saudi",
        "Hyperactive Colombian", "Melancholic Romanian", "Chill Thai Person",
        "Blunt Dutch Person", "Generous Tunisian", "Fierce Cameroonian",
    ],
}

# Flat list kept for pool / exclude logic
_SEED_CONCEPTS: list[str] = [c for cats in _CONCEPTS_BY_CATEGORY.values() for c in cats]

# Weighted category selection — icons intentionally rare
_CATEGORY_WEIGHTS: dict[str, float] = {
    "icon":    0.10,
    "type":    0.28,
    "emotion": 0.20,
    "job":     0.27,
    "country": 0.15,
}

# ── CONCEPT POOL (extends seed with AI-generated ones) ────────────────────────
class ConceptPool:
    """
    Thread-safe in-memory pool.  Generates new AI concepts in the background
    so the pool never runs dry. TTL prevents stale recycling.
    """

    def __init__(self, seed: list[str], min_size: int = 60, ttl: int = 3600):
        self._pool: dict[str, float] = {c: time.time() for c in seed}
        self._min_size = min_size
        self._ttl = ttl
        self._lock = asyncio.Lock()
        self._refilling = False

    def _live_concepts(self) -> list[str]:
        now = time.time()
        return [c for c, ts in self._pool.items() if now - ts < self._ttl]

    async def pick(self, exclude: list[str]) -> str:
        # Weighted category draw — icons are rare (10%)
        categories = list(_CATEGORY_WEIGHTS.keys())
        weights    = [_CATEGORY_WEIGHTS[c] for c in categories]
        category   = random.choices(categories, weights=weights, k=1)[0]

        cat_concepts = _CONCEPTS_BY_CATEGORY.get(category, _SEED_CONCEPTS)
        live_set     = set(self._live_concepts())
        pool = [c for c in cat_concepts if c not in exclude and c in live_set]
        if not pool:
            pool = [c for c in cat_concepts if c not in exclude]
        if not pool:
            pool = [c for c in self._live_concepts() if c not in exclude] or _SEED_CONCEPTS

        concept = random.choice(pool)
        await self._maybe_refill()
        return concept

    async def add(self, concept: str) -> None:
        async with self._lock:
            self._pool[concept] = time.time()

    async def _maybe_refill(self) -> None:
        if self._refilling:
            return
        live = self._live_concepts()
        if len(live) < self._min_size:
            self._refilling = True
            asyncio.create_task(self._refill_task())

    async def _refill_task(self) -> None:
        want = self._min_size - len(self._live_concepts())
        log.info("ConceptPool: generating %d new concepts in background", want)
        tasks = [_generate_concept() for _ in range(max(want, 10))]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, str) and r:
                await self.add(r)
        self._refilling = False
        log.info("ConceptPool size now: %d", len(self._live_concepts()))


_pool = ConceptPool(_SEED_CONCEPTS, min_size=60, ttl=cfg.PERSONA_CONCEPT_CACHE_TTL)


async def _generate_concept() -> str:
    """Generate a fresh persona in a randomly chosen category, matching the seed weight distribution."""
    categories = list(_CATEGORY_WEIGHTS.keys())
    weights    = [_CATEGORY_WEIGHTS[c] for c in categories]
    category   = random.choices(categories, weights=weights, k=1)[0]

    category_hints = {
        "icon":    "A globally famous real person everyone on Earth knows (e.g. Napoleon, Beyoncé, Einstein). Only true worldwide icons.",
        "type":    "A universal everyday character type in 1-3 words (e.g. Angry Dad, Spoiled Teenager, Sore Loser). Instantly understood by any age anywhere.",
        "emotion": "A person defined by a strong emotional state in 2-4 words (e.g. Completely Heartbroken, Wildly Excited, Quietly Furious).",
        "job":     "A worker in a funny or relatable situation in 2-4 words (e.g. Tired Nurse, Panicking Chef, Clueless Intern). Universal jobs only.",
        "country": "A playful national stereotype in 3-4 words (e.g. Polite Canadian, Proud Brazilian, Serious German). Keep it lighthearted.",
    }

    system = (
        "You generate personas for a fun impersonation party game for ALL ages worldwide. "
        f"Today generate a persona of type: {category.upper()}. "
        f"Definition: {category_hints[category]} "
        "Rules: max 4 words, no jargon, no internet slang, universally understandable. "
        "Return ONLY the persona label, no quotes, no punctuation at the end."
    )
    sample = random.sample(_CONCEPTS_BY_CATEGORY[category], min(8, len(_CONCEPTS_BY_CATEGORY[category])))
    user = f"Give me ONE new {category} persona not in: {', '.join(sample)}"
    try:
        raw = await groq_chat(system, user, temperature=1.0, max_tokens=20)
        concept = raw.strip().strip('"'). strip("'")
        if 2 < len(concept) < 60 and "\n" not in concept:
            return concept
    except Exception as exc:
        log.warning("Concept generation failed: %s", exc)
    return ""

# ── LANGUAGE CONFIG ───────────────────────────────────────────────────────────
_LANGS: dict[str, dict] = {
    "en": {"name": "English",    "instruction": "Respond in English."},
    "fr": {"name": "French",     "instruction": "Réponds en français."},
    "es": {"name": "Spanish",    "instruction": "Responde en español."},
    "pt": {"name": "Portuguese", "instruction": "Responda em português."},
    "ar": {"name": "Arabic",     "instruction": "أجب باللغة العربية."},
    "zh": {"name": "Chinese",    "instruction": "用中文回答。"},
    "de": {"name": "German",     "instruction": "Antworte auf Deutsch."},
    "ja": {"name": "Japanese",   "instruction": "日本語で答えてください。"},
    "it": {"name": "Italian",    "instruction": "Rispondi in italiano."},
    "ru": {"name": "Russian",    "instruction": "Отвечай на русском языке."},
}

def lang_inst(lang: str) -> str:
    return _LANGS.get(lang, _LANGS["en"])["instruction"]

def lang_name(lang: str) -> str:
    return _LANGS.get(lang, _LANGS["en"])["name"]

# ── RATE LIMITER (sliding window, in-memory) ──────────────────────────────────
class RateLimiter:
    def __init__(self, limit: int, window: int = 60):
        self._limit = limit
        self._window = window
        self._buckets: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.time()
        bucket = self._buckets.get(key, [])
        bucket = [t for t in bucket if now - t < self._window]
        if len(bucket) >= self._limit:
            return False
        bucket.append(now)
        self._buckets[key] = bucket
        return True

    def cleanup(self) -> None:
        now = time.time()
        self._buckets = {
            k: [t for t in v if now - t < self._window]
            for k, v in self._buckets.items()
            if v
        }

_score_limiter = RateLimiter(limit=cfg.RATE_LIMIT_SCORE_PER_MIN, window=60)

# ── PERSONA LOCALISATION ──────────────────────────────────────────────────────
async def localise_persona(concept: str, lang: str) -> dict:
    lname = lang_name(lang)
    inst  = lang_inst(lang)
    system = (
        f"{inst} "
        f"You localise personas for a fun impersonation game playable by all ages. "
        f"The persona is either a world-famous person (Einstein, Beyoncé…) or a character type/role/emotion. "
        f"Translate/adapt it to {lname}. "
        f"DETERMINER RULES — critical: "
        f"Character types, jobs, and emotional states MUST start with the correct indefinite article in {lname} "
        f"(English: a/an, French: un/une, Spanish: un/una, Portuguese: um/uma, Italian: un/una, German: ein/eine, "
        f"Russian: no article needed, Arabic: no article needed, Chinese: no article needed, Japanese: no article needed). "
        f"Examples in English: 'An Angry Dad', 'A Tired Nurse', 'A Heartbroken Person'. NOT: 'Angry Dad', 'Tired Nurse'. "
        f"Famous people and country demonyms: NO article — just the name (Einstein, A Brazilian is fine). "
        f"Max 5 words total. Be idiomatic and natural in {lname}. "
        f"Add one fitting emoji. "
        f"Return ONLY raw JSON: {{\"label\": \"...\", \"emoji\": \"...\"}}"
    )
    data = await groq_json(
        system,
        f'Persona concept: "{concept}"',
        temperature=0.7,
        max_tokens=80,
    )
    return {
        "concept":  concept,
        "label":    str(data.get("label", concept)),
        "emoji":    str(data.get("emoji", "🎭")),
        "lang":     lang,
    }

# ── SCORING HELPERS ───────────────────────────────────────────────────────────
_GRADE_THRESHOLDS = [(90, "S"), (80, "A"), (65, "B"), (50, "C"), (35, "D")]

def score_to_grade(score: int) -> str:
    for threshold, grade in _GRADE_THRESHOLDS:
        if score >= threshold:
            return grade
    return "F"

# ── APP LIFECYCLE ─────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("PersonaDuel starting (ENV=%s, model=%s)", cfg.ENV, cfg.GROQ_MODEL)
    # Warm up: pre-generate a batch of extra concepts
    asyncio.create_task(_pool._refill_task())
    yield
    # Teardown
    if _groq_client and not _groq_client.is_closed:
        await _groq_client.aclose()
    log.info("PersonaDuel shutdown complete")

# ── FASTAPI APP ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="PersonaDuel",
    version="2.0.0",
    docs_url="/docs" if cfg.ENV != "production" else None,
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cfg.CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

def _firebase() -> dict:
    return {
        "apiKey":            cfg.FIREBASE_API_KEY,
        "authDomain":        cfg.FIREBASE_AUTH_DOMAIN,
        "projectId":         cfg.FIREBASE_PROJECT_ID,
        "storageBucket":     cfg.FIREBASE_STORAGE_BUCKET,
        "messagingSenderId": cfg.FIREBASE_MESSAGING_SENDER_ID,
        "appId":             cfg.FIREBASE_APP_ID,
    }

def _ctx(request: Request, **extra) -> dict:
    return {"request": request, "firebaseConfig": _firebase(), **extra}

# ── REQUEST ID MIDDLEWARE ─────────────────────────────────────────────────────
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    rid = str(uuid.uuid4())[:8]
    request.state.request_id = rid
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    return response

# ── PAGES ─────────────────────────────────────────────────────────────────────
@app.get("/",               response_class=HTMLResponse)
async def page_home(request: Request):
    return templates.TemplateResponse("index.html", _ctx(request))

@app.get("/login",          response_class=HTMLResponse)
async def page_login(request: Request):
    return templates.TemplateResponse("login.html", _ctx(request))

@app.get("/signup",         response_class=HTMLResponse)
async def page_signup(request: Request):
    return templates.TemplateResponse("signup.html", _ctx(request))

@app.get("/duel",           response_class=HTMLResponse)
async def page_duel(request: Request):
    return templates.TemplateResponse("duel.html", _ctx(request))

@app.get("/duel/{code}",    response_class=HTMLResponse)
async def page_duel_room(request: Request, code: str):
    return templates.TemplateResponse("duel_room.html", _ctx(request, code=code.upper()))

@app.get("/leaderboard",    response_class=HTMLResponse)
async def page_leaderboard(request: Request):
    return templates.TemplateResponse("leaderboard.html", _ctx(request))

# ── HEALTH ────────────────────────────────────────────────────────────────────
@app.get("/health", tags=["ops"])
async def health():
    return {
        "status": "ok",
        "model":  cfg.GROQ_MODEL,
        "pool":   len(_pool._live_concepts()),
    }

# ── API: PERSONA ──────────────────────────────────────────────────────────────
@app.get("/api/persona", tags=["game"])
async def api_persona(
    lang:    str = Query("en", min_length=2, max_length=5),
    exclude: str = Query("", description="Comma-separated concepts already seen"),
):
    """Return a fresh localised persona, avoiding already-seen concepts."""
    excluded = [e.strip() for e in exclude.split(",") if e.strip()]
    concept  = await _pool.pick(excluded)
    persona  = await localise_persona(concept, lang)
    return JSONResponse(persona)


@app.get("/api/persona/concept/{concept:path}", tags=["game"])
async def api_persona_by_concept(
    concept: str,
    lang: str = Query("en", min_length=2, max_length=5),
):
    """
    Re-localise a specific concept (used by duel rooms so both players
    see the same persona in their own language).
    """
    concept = concept.lower().strip()
    live    = _pool._live_concepts()
    if concept not in live and concept not in _SEED_CONCEPTS:
        # Accept unknown but AI-generated concepts gracefully
        await _pool.add(concept)
    persona = await localise_persona(concept, lang)
    return JSONResponse(persona)


# ── API: SCORE ────────────────────────────────────────────────────────────────
class ScoreRequest(BaseModel):
    persona_label: str = Field(..., min_length=1,  max_length=200)
    concept:       str = Field(..., min_length=1,  max_length=200)
    user_text:     str = Field(..., min_length=5,  max_length=2000)
    lang:          str = Field("en", min_length=2, max_length=5)

    @field_validator("user_text")
    @classmethod
    def no_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("user_text cannot be blank")
        return v.strip()


@app.post("/api/score", tags=["game"])
async def api_score(req: ScoreRequest, request: Request):
    ip = request.client.host if request.client else "anon"
    if not _score_limiter.allow(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Slow down!")

    inst   = lang_inst(req.lang)
    system = (
        f"You are a funny, sharp AI judge for a persona impersonation game. {inst} "
        f'The player tried to write AS the persona: "{req.persona_label}" (concept: "{req.concept}"). '
        "Score them on how well they embodied it. "
        "Be funny, slightly savage. Verdict must be in the player's language. "
        "Return ONLY raw JSON, no markdown:\n"
        '{"score":<0-100>,"grade":"<S|A|B|C|D|F>",'
        '"verdict":"<funny one-liner under 20 words>",'
        '"breakdown":{"vocabulary":<0-100>,"tone":<0-100>,'
        '"authenticity":<0-100>,"creativity":<0-100>}}'
    )
    data = await groq_json(
        system,
        f'Player wrote: "{req.user_text}"\nScore them.',
        temperature=0.85,
        max_tokens=300,
    )

    # Sanitise / guarantee fields
    score = max(0, min(100, int(data.get("score", 50))))
    bd    = data.get("breakdown", {})
    return JSONResponse({
        "score":   score,
        "grade":   data.get("grade") or score_to_grade(score),
        "verdict": str(data.get("verdict", "Not bad, not great.")),
        "breakdown": {
            "vocabulary":   max(0, min(100, int(bd.get("vocabulary",   50)))),
            "tone":         max(0, min(100, int(bd.get("tone",         50)))),
            "authenticity": max(0, min(100, int(bd.get("authenticity", 50)))),
            "creativity":   max(0, min(100, int(bd.get("creativity",   50)))),
        },
    })


# ── API: DUEL SCORE ───────────────────────────────────────────────────────────
class DuelScoreRequest(BaseModel):
    persona_label:  str = Field(..., min_length=1,  max_length=200)
    concept:        str = Field(..., min_length=1,  max_length=200)
    player_a_text:  str = Field(..., min_length=5,  max_length=2000)
    player_b_text:  str = Field(..., min_length=5,  max_length=2000)
    lang:           str = Field("en", min_length=2, max_length=5)

    @field_validator("player_a_text", "player_b_text")
    @classmethod
    def no_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text cannot be blank")
        return v.strip()


@app.post("/api/duel/score", tags=["game"])
async def api_duel_score(req: DuelScoreRequest, request: Request):
    ip = request.client.host if request.client else "anon"
    if not _score_limiter.allow(ip):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Slow down!")

    inst   = lang_inst(req.lang)
    system = (
        f"You are a funny AI judge for a persona impersonation duel. {inst} "
        f'Both players wrote AS: "{req.persona_label}" (concept: "{req.concept}"). '
        "Score each independently. Verdicts and battle_comment must match the players' language. "
        "Be savage but fair. "
        "Return ONLY raw JSON, no markdown:\n"
        '{"player_a":{"score":<0-100>,"grade":"<S/A/B/C/D/F>","verdict":"<funny under 15 words>"},'
        '"player_b":{"score":<0-100>,"grade":"<S/A/B/C/D/F>","verdict":"<funny under 15 words>"},'
        '"winner":"<a|b|tie>","battle_comment":"<funny comparison under 20 words>"}'
    )
    data = await groq_json(
        system,
        f'Player A: "{req.player_a_text}"\nPlayer B: "{req.player_b_text}"\nScore both.',
        temperature=0.85,
        max_tokens=400,
    )

    def _player(raw: dict) -> dict:
        sc = max(0, min(100, int(raw.get("score", 50))))
        return {
            "score":   sc,
            "grade":   raw.get("grade") or score_to_grade(sc),
            "verdict": str(raw.get("verdict", "Interesting attempt.")),
        }

    pa = _player(data.get("player_a", {}))
    pb = _player(data.get("player_b", {}))

    # Derive winner from scores if AI hallucinated the field
    raw_winner = str(data.get("winner", "")).lower()
    if raw_winner not in ("a", "b", "tie"):
        if pa["score"] > pb["score"]:
            raw_winner = "a"
        elif pb["score"] > pa["score"]:
            raw_winner = "b"
        else:
            raw_winner = "tie"

    return JSONResponse({
        "player_a":       pa,
        "player_b":       pb,
        "winner":         raw_winner,
        "battle_comment": str(data.get("battle_comment", "A close battle!")),
    })


# ── API: GENERATE CONCEPT (admin / debug) ─────────────────────────────────────
@app.post("/api/concept/generate", tags=["ops"], include_in_schema=cfg.ENV != "production")
async def api_generate_concept():
    """Force-generate and add a fresh concept to the pool."""
    concept = await _generate_concept()
    if concept:
        await _pool.add(concept)
        return {"concept": concept, "pool_size": len(_pool._live_concepts())}
    raise HTTPException(502, "Concept generation failed")


# ── GLOBAL ERROR HANDLER ──────────────────────────────────────────────────────
@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    rid = getattr(request.state, "request_id", "?")
    log.exception("[%s] Unhandled error: %s", rid, exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": rid},
    )