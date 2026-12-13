import { useSyncExternalStore } from "react";

/**
 * The user's choice about sending specimen photos to Google Gemini through
 * Firebase AI Logic. It lives in this browser's localStorage only.
 *
 * - "allow": a scan sends the photo to cloud Gemini (one vision call).
 * - "deny": the photo never goes to Gemini. Scans rank the measured colour
 *   brief only (Gemini Nano on this computer, or cloud Gemini with text only).
 * - null: not asked yet. The identify page asks before the first scan.
 */
export const PHOTO_CONSENT_KEY = "fieldbench.photoConsent.v1";
export const PHOTO_CONSENT = Object.freeze({ ALLOW: "allow", DENY: "deny" });

const EVENT = "fieldbench:photo-consent";
const VALUES = new Set(Object.values(PHOTO_CONSENT));

function storage() {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    // Some privacy modes throw on any access to localStorage.
    return null;
  }
}

export function getPhotoConsent() {
  try {
    const value = storage()?.getItem(PHOTO_CONSENT_KEY);
    return VALUES.has(value) ? value : null;
  } catch {
    return null;
  }
}

export function photoSharingAllowed() {
  return getPhotoConsent() === PHOTO_CONSENT.ALLOW;
}

function announce() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(EVENT));
}

export function setPhotoConsent(value) {
  if (!VALUES.has(value)) throw new Error(`Unknown photo consent value: ${value}`);
  try {
    storage()?.setItem(PHOTO_CONSENT_KEY, value);
  } catch {
    // Storage full or blocked: the choice holds for nothing beyond this call.
  }
  announce();
}

export function clearPhotoConsent() {
  try {
    storage()?.removeItem(PHOTO_CONSENT_KEY);
  } catch {
    // Nothing to clear.
  }
  announce();
}

export function subscribePhotoConsent(listener) {
  if (typeof window === "undefined") return () => {};
  const onStorage = (event) => {
    if (event.key === null || event.key === PHOTO_CONSENT_KEY) listener();
  };
  window.addEventListener(EVENT, listener);
  window.addEventListener("storage", onStorage);
  return () => {
    window.removeEventListener(EVENT, listener);
    window.removeEventListener("storage", onStorage);
  };
}

/** The current choice, kept in sync across components and tabs. */
export function usePhotoConsent() {
  return useSyncExternalStore(subscribePhotoConsent, getPhotoConsent, () => null);
}
