import { getApps, initializeApp } from "firebase/app";
import { initializeAppCheck, ReCaptchaV3Provider } from "firebase/app-check";
import { GoogleAIBackend, getAI } from "firebase/ai";
import { fetchAndActivate, getRemoteConfig, getValue } from "firebase/remote-config";

const config = {
  apiKey: process.env.REACT_APP_FIREBASE_API_KEY,
  authDomain: process.env.REACT_APP_FIREBASE_AUTH_DOMAIN,
  projectId: process.env.REACT_APP_FIREBASE_PROJECT_ID,
  appId: process.env.REACT_APP_FIREBASE_APP_ID,
  messagingSenderId: process.env.REACT_APP_FIREBASE_MESSAGING_SENDER_ID,
};

const filled = (value) => Boolean(value) && !String(value).includes("REPLACE");

export const firebaseConfigured = filled(config.apiKey) && filled(config.appId) && filled(config.projectId) && filled(config.messagingSenderId);

const FALLBACK = { modelName: "gemini-3.5-flash-lite", threshold: 0.55 };

let app = null;
let ai = null;

const isProduction = process.env.NODE_ENV === "production";

/**
 * The Firebase AI Logic instance, or null when Gemini must not be called.
 *
 * A production build without a reCAPTCHA site key has no App Check, so anyone
 * could reuse its config to spend the project's Gemini quota. It returns null
 * and scans fall back to the colour shortlist. The App Check debug token is
 * honoured only in development builds, because a production bundle would ship
 * it to every visitor.
 */
export function firebaseAI() {
  if (!firebaseConfigured) return null;
  if (ai) return ai;
  const siteKey = process.env.REACT_APP_FIREBASE_RECAPTCHA_SITE_KEY;
  const debug = isProduction ? "" : process.env.REACT_APP_FIREBASE_APPCHECK_DEBUG_TOKEN;
  if (!siteKey && !debug) {
    if (isProduction) {
      console.warn("Gemini is off: set REACT_APP_FIREBASE_RECAPTCHA_SITE_KEY so App Check can protect it.");
    }
    return null;
  }
  if (debug) {
    window.FIREBASE_APPCHECK_DEBUG_TOKEN = debug === "true" ? true : debug;
  }
  app = getApps()[0] || initializeApp(config);
  initializeAppCheck(app, {
    provider: new ReCaptchaV3Provider(siteKey || "debug"),
    isTokenAutoRefreshEnabled: true,
  });
  // Limited-use tokens let App Check replay protection reject a captured token.
  ai = getAI(app, { backend: new GoogleAIBackend(), useLimitedUseAppCheckTokens: true });
  return ai;
}

export async function hybridSettings() {
  if (!firebaseConfigured || !firebaseAI()) return FALLBACK;
  try {
    const remote = getRemoteConfig(app);
    // Fetch on every load only while developing. Production keeps the SDK's
    // cached values for 12 hours, so each visit does not hit Remote Config.
    remote.settings.minimumFetchIntervalMillis = process.env.NODE_ENV === "development" ? 0 : 12 * 60 * 60 * 1000;
    remote.defaultConfig = {
      gemini_model_name: FALLBACK.modelName,
      cloud_escalation_threshold: String(FALLBACK.threshold),
    };
    await fetchAndActivate(remote);
    const name = getValue(remote, "gemini_model_name").asString().trim();
    const threshold = Number(getValue(remote, "cloud_escalation_threshold").asString());
    return {
      modelName: name || FALLBACK.modelName,
      threshold: threshold > 0 ? Math.min(threshold, 0.96) : FALLBACK.threshold,
    };
  } catch {
    return FALLBACK;
  }
}

/**
 * The Firebase app for Auth, or null without Firebase config. App Check is set
 * up first when firebaseAI() can, so later calls share one initialised app.
 */
export function firebaseApp() {
  if (!firebaseConfigured) return null;
  firebaseAI();
  return getApps()[0] || initializeApp(config);
}
