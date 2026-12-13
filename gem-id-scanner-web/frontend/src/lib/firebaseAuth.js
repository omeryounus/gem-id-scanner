// Anonymous Firebase Auth for the hosted backend. The backend verifies the ID
// token and keys this browser's gallery and records on its uid.
import { firebaseApp } from "@/lib/firebaseApp";

let userPromise = null;

async function currentUser() {
  const app = firebaseApp();
  if (!app) return null;
  const { getAuth, signInAnonymously } = await import("firebase/auth");
  const auth = getAuth(app);
  await auth.authStateReady();
  return auth.currentUser || (await signInAnonymously(auth)).user;
}

/** A fresh Firebase ID token, or null when Firebase is not configured or sign-in fails. */
export async function firebaseIdToken() {
  if (!userPromise) {
    userPromise = currentUser().catch((error) => {
      userPromise = null;
      throw error;
    });
  }
  const user = await userPromise;
  return user ? user.getIdToken() : null;
}
