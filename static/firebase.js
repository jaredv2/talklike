// ── FIREBASE CONFIG ───────────────────────────────────────────────────────────
// These values are injected from the server via window.firebaseConfig.
// Set environment variables: FIREBASE_API_KEY, FIREBASE_AUTH_DOMAIN, etc.
const FIREBASE_CONFIG = window.firebaseConfig || {
  apiKey: "",
  authDomain: "",
  projectId: "",
  storageBucket: "",
  messagingSenderId: "",
  appId: "",
};

// ── SDK IMPORTS (from CDN) ────────────────────────────────────────────────────
// These are loaded via <script> tags injected at runtime.
// We use compat SDK (v9 compat) for simplicity.

(function loadFirebaseSDK() {
  const scripts = [
    "https://www.gstatic.com/firebasejs/10.12.2/firebase-app-compat.js",
    "https://www.gstatic.com/firebasejs/10.12.2/firebase-auth-compat.js",
    "https://www.gstatic.com/firebasejs/10.12.2/firebase-firestore-compat.js",
  ];

  let loaded = 0;
  scripts.forEach((src) => {
    const s = document.createElement("script");
    s.src = src;
    s.onload = () => {
      loaded++;
      if (loaded === scripts.length) initFirebase();
    };
    document.head.appendChild(s);
  });
})();

let _auth = null;
let _db = null;
let _authCallbacks = [];
let _authResolved = false;
let _currentUser = null;

function initFirebase() {
  if (!firebase.apps.length) {
    firebase.initializeApp(FIREBASE_CONFIG);
  }
  _auth = firebase.auth();
  _db = firebase.firestore();

  _auth.onAuthStateChanged((user) => {
    _currentUser = user;
    _authResolved = true;
    _authCallbacks.forEach((cb) => cb(user));
    _authCallbacks = [];
  });
}

// ── PUBLIC API ────────────────────────────────────────────────────────────────

function onAuthStateChanged(cb) {
  if (_authResolved) {
    cb(_currentUser);
    return;
  }
  _authCallbacks.push(cb);
}

function getCurrentUser() {
  return _currentUser;
}

async function firebaseLogin(email, password) {
  return _auth.signInWithEmailAndPassword(email, password);
}

async function firebaseSignup(email, password, username) {
  const cred = await _auth.createUserWithEmailAndPassword(email, password);
  await cred.user.updateProfile({ displayName: username });
  // Create user doc
  await _db.collection("users").doc(cred.user.uid).set({
    uid: cred.user.uid,
    username,
    email,
    totalScore: 0,
    duelWins: 0,
    duelsPlayed: 0,
    createdAt: Date.now(),
  });
  return cred;
}

async function firebaseLogout() {
  return _auth.signOut();
}

// Firestore helpers
async function firestoreSet(collection, docId, data) {
  return _db.collection(collection).doc(docId).set(data);
}

async function firestoreGet(collection, docId) {
  const snap = await _db.collection(collection).doc(docId).get();
  return snap.exists ? snap.data() : null;
}

async function firestoreUpdate(collection, docId, data) {
  return _db.collection(collection).doc(docId).update(data);
}

async function firestoreGetAll(collection) {
  const snap = await _db.collection(collection).get();
  return snap.docs.map((d) => d.data());
}

function firestoreListen(collection, docId, callback) {
  return _db
    .collection(collection)
    .doc(docId)
    .onSnapshot((snap) => {
      callback(snap.exists ? snap.data() : null);
    });
}

// ── UI HELPERS ────────────────────────────────────────────────────────────────
const GRADE_COLORS = {
  S: "#f4a261",
  A: "#2a9d8f",
  B: "#457b9d",
  C: "#e9c46a",
  D: "#e76f51",
  F: "#c1121f",
};

function renderAuthNav(user) {
  const el = document.getElementById("authNav");
  if (!el) return;
  if (user) {
    el.innerHTML = `
      <span style="font-size:13px;color:#555;padding:4px 8px;">👤 ${escHtml(user.displayName || user.email)}</span>
      <button onclick="doLogout()" style="font-family:inherit;font-size:13px;border:2px solid #222;border-radius:6px;padding:4px 10px;background:#fff;cursor:pointer;">Log out</button>
    `;
  } else {
    el.innerHTML = `
      <a href="/login" style="font-size:13px;color:#555;text-decoration:none;padding:4px 8px;border:2px solid #ddd;border-radius:6px;">Log in</a>
      <a href="/signup" style="font-size:13px;color:#fff;background:#222;text-decoration:none;padding:5px 12px;border:2px solid #222;border-radius:6px;font-weight:bold;">Sign up</a>
    `;
  }
}

async function doLogout() {
  await firebaseLogout();
  window.location.href = "/";
}

function escHtml(s) {
  if (!s) return "";
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}
