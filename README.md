# Talk Like 🎭

Persona impersonation game with solo play, duels, auth, and leaderboard.

## Stack
- **Backend**: FastAPI + Groq (llama-3.3-70b-versatile)
- **Frontend**: Vanilla HTML/CSS/JS, Comic Neue font
- **Auth + DB**: Firebase Auth + Firestore
- **Deploy**: Vercel

## Setup

### 1. Firebase
1. Create project at https://console.firebase.google.com
2. Enable **Authentication → Email/Password**
3. Enable **Firestore** (start in test mode)
4. Copy your config into `static/firebase.js` (replace the REPLACE_WITH_* values)

### 2. Local run
```bash
pip install -r requirements.txt
export GROQ_API_KEY=your_groq_key
uvicorn main:app --reload
```
Open http://localhost:8000

### 3. Deploy on Vercel
1. Push to GitHub
2. Import on vercel.com
3. Add env var: `GROQ_API_KEY=your_key`
4. Deploy — done

## Project Structure
```
talklike/
├── main.py                  # FastAPI + Groq scoring endpoints
├── requirements.txt
├── vercel.json
├── templates/
│   ├── index.html           # Solo play
│   ├── login.html           # Login
│   ├── signup.html          # Signup
│   ├── duel.html            # Create/join duel
│   ├── duel_room.html       # Live duel room
│   └── leaderboard.html     # Global leaderboard
└── static/
    ├── style.css            # Shared styles (Comic Neue, flat UI)
    ├── i18n.js              # All translations (EN FR ES PT AR ZH)
    ├── firebase.js          # Firebase Auth + Firestore client
    └── app.js               # Solo play game logic
```

## Duel Flow
1. Login → `/duel` → Create duel → get 6-char code
2. Share code with opponent → they go to `/duel` → Join
3. Both land in `/duel/[CODE]` → game auto-starts
4. Each round: same persona → both type → timer → submit
5. Host triggers scoring → AI scores both → side-by-side result
6. Repeat until win condition (rounds / score target / infinite)

## Adding Languages
In `static/i18n.js`, add a new key to `TRANSLATIONS` and the patch object at the bottom.
Then add an `<option>` in the `<select>` in each HTML template.

## Firestore Rules (paste in Firebase console)
```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /users/{uid} {
      allow read: if true;
      allow write: if request.auth != null && request.auth.uid == uid;
    }
    match /duels/{code} {
      allow read: if true;
      allow create: if request.auth != null;
      allow update: if request.auth != null;
    }
  }
}
```
