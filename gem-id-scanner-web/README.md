# Gem ID Scanner for web

Chrome client for the same catalog as the iPhone.

A scan re-encodes the photo through a canvas (which drops EXIF, including GPS), measures colour in the browser, then makes one Firebase AI Logic call in the common case:

- **Photo sharing allowed:** one cloud Gemini vision call on the photo. Gemini Nano ranks the colour brief first only when that rank could be kept: `cloud_escalation_threshold` is at or below Nano's 0.70 cap and Chrome reports the model as already downloaded. That pass is free and stays in the browser.
- **Vision failed or returned no catalog id:** the Nano rank if one was made, otherwise one colour-brief text rank (Gemini Nano, else cloud Gemini with text only).
- **Photo sharing declined:** the photo never goes to Gemini. One colour-brief text rank, as above.
- **Nothing usable:** the colour shortlist. Its candidates carry confidence 0 and "Colour match only"; the colour score stays in `shortlist` and is never shown as a percentage.

The result names the route: `on_device`, `cloud_text`, `cloud_vision`, or `shortlist`. The page does not embed a Gemini API key.

Before the first photo could reach Gemini, the identify page asks once, naming Google Gemini via Firebase AI Logic, with **Allow** and **Keep photos on this computer**. The choice is stored in this browser's localStorage (`src/lib/photoConsent.js`) and can be changed on the Privacy page.

## Run it

```bash
cd gem-id-scanner-web/frontend
npm install
npm start
```

Live demo: https://field-bench-gem.web.app

With no `REACT_APP_BACKEND_URL`, the app runs on its own. `src/lib/localApi.js` answers the same routes as the backend, keeping the catalog, scans, and records in localStorage and photos in IndexedDB. That is how the hosted demo runs. Set `REACT_APP_BACKEND_URL` to use [the backend](../gem-id-scanner-backend/) instead.

Set these in `frontend/.env` before a hybrid scan. Without the Firebase values, scans use the colour shortlist.

```
REACT_APP_BACKEND_URL=http://localhost:8000
REACT_APP_FIREBASE_API_KEY=
REACT_APP_FIREBASE_AUTH_DOMAIN=
REACT_APP_FIREBASE_PROJECT_ID=
REACT_APP_FIREBASE_APP_ID=
REACT_APP_FIREBASE_MESSAGING_SENDER_ID=
REACT_APP_FIREBASE_RECAPTCHA_SITE_KEY=
REACT_APP_FIREBASE_APPCHECK_DEBUG_TOKEN=true
```

Use a Firebase web app in the same project as the iOS app. Enforce App Check for Firebase AI Logic, and register the debug token the first launch prints. Enable the Gemini Developer API. Publish Remote Config `gemini_model_name` = `gemini-3.5-flash-lite` and `cloud_escalation_threshold` = `0.55`. A threshold above 0.70 turns off the on-device first pass, because a Nano rank can never reach it.

Remote Config is fetched on every load in development (`npm start`). Production builds cache it for 12 hours, so a console change can take that long to reach a returning visitor.

Gemini Nano needs Chrome on desktop, version 139 or newer, with `chrome://flags/#prompt-api-for-gemini-nano-multimodal-input` set to Enabled. The first scan calls `initializeDeviceModel()` from the click that started it, so the model downloads in the background; a scan never waits for that download.

When a backend URL is set, the client stores records through [the backend API](../gem-id-scanner-backend/openapi.yaml). A cloud-vision photo is the only scan image that API stores. The backend checks a Firebase ID token on every request, so turn on the Anonymous sign-in provider in Firebase Authentication. The app signs in anonymously on first launch and claims any records made under the older session header.

## Tests

```bash
cd gem-id-scanner-web/frontend
CI=true npm test -- --watchAll=false
```

Jest (through `craco test`) runs `src/**/*.test.js`. `craco.config.js` maps the `@/` alias for Jest. The tests cover the pure helpers in `src/lib/hybridIdentify.js`, the photo consent store, and the scan routing, with `firebase/ai`, `@/lib/firebaseApp` and `@/lib/colorShortlist` replaced by Jest mocks, so no network or canvas is needed. GitHub Actions runs them and `npm run build:hosting` on every pull request.

## Deploy to Firebase Hosting

```bash
cd gem-id-scanner-web/frontend
npm run build:hosting   # builds with no backend URL and no App Check debug token
cd ..
firebase deploy --only hosting --project field-bench-gem
```

A production build never uses the App Check debug token, even if one is set, and it does not call Gemini at all unless `REACT_APP_FIREBASE_RECAPTCHA_SITE_KEY` is set. Without the site key, hosted scans fall back to the colour shortlist. Set the key before you deploy, then turn on App Check enforcement and replay protection for Firebase AI Logic in the Firebase console.

`firebase.json` sends `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options: DENY` and a `Permissions-Policy` (camera for this site only, no microphone or geolocation) on every route. There is no Content-Security-Policy yet.
