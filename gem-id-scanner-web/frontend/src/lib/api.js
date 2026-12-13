import axios from "axios";
import { firebaseIdToken } from "@/lib/firebaseAuth";
import { LOCAL_PREFIX, localAdapter, localFileUrl } from "@/lib/localApi";

const KEY = "fieldbench.session";
const CLAIMED_KEY = "fieldbench.session.claimed";
const BASE = (process.env.REACT_APP_BACKEND_URL || "").trim();

// No backend URL: the app answers its own API from browser storage.
export const localMode = !BASE;
export const backendUrl = BASE;

// The pre-Firebase browser id. A hosted backend accepts it only in development
// (ALLOW_SESSION_HEADER=1); otherwise it is sent once, with an ID token, to move
// data saved under it to the signed-in user.
const hadLegacySession = Boolean(localStorage.getItem(KEY));

function getSessionId() {
  let id = localStorage.getItem(KEY);
  if (!id) {
    id = crypto.randomUUID();
    localStorage.setItem(KEY, id);
  }
  return id;
}

export const sessionId = getSessionId();
if (!hadLegacySession) localStorage.setItem(CLAIMED_KEY, "1");

export const timeZone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
};

export const api = axios.create({
  baseURL: `${BASE}/api`,
  ...(localMode ? { adapter: localAdapter } : {}),
});

async function authToken() {
  try {
    return await firebaseIdToken();
  } catch (error) {
    console.warn("Firebase sign-in failed; falling back to the development session header.", error);
    return null;
  }
}

let claim = null;
function claimLegacySession(token) {
  if (localStorage.getItem(CLAIMED_KEY)) return null;
  if (!claim) {
    claim = axios
      .post(`${BASE}/api/session/claim`, null, { headers: { Authorization: `Bearer ${token}`, "X-Session-Id": sessionId } })
      .then(() => localStorage.setItem(CLAIMED_KEY, "1"))
      .catch(() => {}); // try again on the next page load
  }
  return claim;
}

if (!localMode) {
  api.interceptors.request.use(async (config) => {
    const tz = timeZone();
    if (tz) config.headers["X-Timezone"] = tz;
    // Shared specimen pages are public and need no sign-in.
    if ((config.url || "").startsWith("/specimens/")) return config;
    const token = await authToken();
    if (token) {
      await claimLegacySession(token);
      config.headers.Authorization = `Bearer ${token}`;
    } else {
      config.headers["X-Session-Id"] = sessionId;
    }
    return config;
  });
}

/**
 * The src for a stored photo. Local mode resolves its "local:" paths; a hosted
 * backend sends a short-lived signed URL (photo_url, or url on gallery photos).
 */
export const fileUrl = (path, signedUrl) => {
  if (path && path.startsWith(LOCAL_PREFIX)) return localFileUrl(path);
  return signedUrl ? `${BASE}${signedUrl}` : null;
};

export const errMsg = (e, fallback = "Something went wrong") => {
  const d = e?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg).join(", ");
  return fallback;
};
