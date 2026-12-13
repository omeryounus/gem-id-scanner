# Gem ID Scanner backend

HTTP API shared by the web app, Android, and later by the iOS app when it syncs a collection.

The iOS app does not call this API yet. It identifies on device with Firebase AI Logic and keeps specimens in SwiftData. The only cloud write today is opt-in correction labels in Firestore. Those rules are in [`firebase/firestore.rules`](firebase/firestore.rules). Deploy them from this directory:

```bash
firebase deploy --only firestore:rules
```

`GoogleService-Info.plist` and debug tokens stay out of git.

## Run it

```bash
cd gem-id-scanner-backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# put the settings below in .env or the environment
.venv/bin/uvicorn server:app --port 8000
```

The server never calls a model. Identification runs in the clients through Firebase AI Logic. `POST /api/identify` is a colour-shortlist fallback for a web build without Firebase config. Photos are written to `UPLOADS_DIR`.

### Settings

| Variable | Required | Meaning |
| --- | --- | --- |
| `MONGO_URL`, `DB_NAME` | yes | MongoDB connection. The server refuses to start without them. |
| `FILE_URL_SECRET` | yes, outside dev | At least 32 characters. Signs photo URLs. Generate with `python -c "import secrets; print(secrets.token_hex(32))"`. Changing it invalidates photo URLs already handed out (clients refetch). |
| `FIREBASE_PROJECT_ID` | yes | The Firebase project whose Auth issues the clients' ID tokens. Verifying a token needs only this, not a service-account key. |
| `GOOGLE_APPLICATION_CREDENTIALS` | optional | Path to a service-account JSON for firebase-admin. Leave it unset on Google Cloud, where default credentials apply. |
| `CORS_ORIGINS` | yes, outside dev | Comma-separated web origins, for example `https://fieldbench.web.app,https://fieldbench.firebaseapp.com`. `*` is ignored. An empty value allows no browser origin. |
| `ALLOW_SESSION_HEADER` | dev only | `1` turns on development mode: requests may authenticate with the old client-chosen `X-Session-Id` header, and `FILE_URL_SECRET` and `CORS_ORIGINS` may be left unset (a random secret and `http://localhost:3000` are used). Never set it in production. |
| `UPLOADS_DIR` | optional | Where photos are stored (default `./uploads`). |

### Auth

Every user endpoint needs `Authorization: Bearer <Firebase ID token>`. Anonymous Firebase Auth is enough. The token's uid is stored in each document's `session_id` field, so the field name and the queries are unchanged from the session-id version.

Data saved before this change sits under the old browser-chosen session ids. `POST /api/session/claim` with both a valid ID token and the old `X-Session-Id` moves it to the signed-in uid; the web app calls it once per browser. Holding the old id was already full access to that data, so this grants nothing new. Remove the endpoint once old browsers have migrated.

### Requests and responses

- `X-Timezone` (optional, an IANA name such as `America/Vancouver`): the daily scan limit resets at midnight in that zone, like the iOS app. A missing or unknown zone means UTC. A client can move its own boundary by switching zones, which at most lets it start the next day's scans early once.
- Responses that carry `photo_path` (analyses, records) also carry `photo_url`; photos carry `url`. These are signed relative URLs, `/api/files/<path>?exp=<unix>&sig=<hex>`, valid for one to two hours and served with `Cache-Control: private`. Refetch the list for fresh ones. `?sid=` URLs no longer work.
- Uploads are decoded with Pillow, turned upright from their EXIF orientation and re-encoded (JPEG quality 88; PNG stays PNG; WEBP becomes JPEG) without EXIF, GPS or other metadata. The stored type comes from the decoded image, not the client's header. Images over 40 megapixels or 12 MB are refused, and undecodable files get a 400.
- Records take `photo_id` and `analysis_id`, which must belong to the caller (400 otherwise). `photo_path` is still accepted when it is the storage path of the caller's own photo.
- Sharing is opt-in. `POST /api/records/{id}/share` (optional body `{"show_location": false}`) creates the public link `/s/<share_token>`; `DELETE` on the same path revokes it. The public view hides the location unless `show_location` is true, and its photo is sent with `Cache-Control: private, no-store`.
- Deleting a photo deletes its bytes and detaches it from records and analyses. Deleting a record kills its share link; the photo stays in the gallery.
- Daily scans are counted with an atomic per-user, per-day counter. The 20-record and 200-photo caps insert first and roll back when the count goes over, so the caps hold under concurrent requests (two racing requests for the last slot may both be refused).
- Map lookups (Nominatim, at most one request per second) run after the response is sent. A new location appears on the map on the next fetch.

Records shared before opt-in sharing keep their old `share_token`, so printed labels keep working. To revoke those automatic links in one go:

```js
db.records.updateMany({ share_token: { $exists: true }, shared_at: { $exists: false } }, { $unset: { share_token: "" } })
```

## Tests

```bash
cd gem-id-scanner-backend
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest
```

The API tests run the app in-process against `mongomock_motor`, with uploads in a temp folder, no network and a stubbed Firebase token check. Without the dev requirements they are skipped locally; in CI (`CI=true`) a missing dependency fails them. CI (`.github/workflows/ci.yml`) runs the same command on Python 3.13.

`openapi.yaml` is generated from the app. After changing a route or a model, run `python scripts/export_openapi.py` and commit the result; `tests/test_openapi.py` fails with a diff when the file is out of date.

## API contract

The contract is [`openapi.yaml`](openapi.yaml), generated from `server.py`. The web prompt in [`../gem-id-scanner-web/AGENT_PROMPT.md`](../gem-id-scanner-web/AGENT_PROMPT.md) is the product spec for the responses.

Rules for every analysis response:

- Names come from the catalog of about 60 species in `gem-id-scanner-ios/GemIDScanner/Sources/Database/MineralDatabase.swift`. Do not add species to make the list look larger.
- `confidence` is at most `0.96`, and at most `0.70` for an on-device rank. `confidence_raw` keeps the clamped model value and `capped` says whether the cap applied.
- The server's `band` is High at 0.85 and above, Medium from 0.6, Low from 0.35 and Inconclusive below. The iOS app shows its own bands: Confirmed at 0.85 to 0.96, Likely at 0.55 up to 0.85, Best Guesses below 0.55.
- `engine` is `on_device`, `cloud_text`, `cloud_vision`, or `shortlist`.
- `photo_left_device` is true only when the image bytes were sent to a model. A shortlist or an on-device rank keeps it false, and the server stores the photo only for `cloud_vision`.
- There is no two-stage agreement formula. On the `cloud_vision` route iOS passes Gemini's vision confidence through unchanged, subject to the 0.96 cap; the server stores the single rank a client sends.
- Store the photo for the user's gallery and record. Do not put photo bytes on a correction document.

Do not put a model API key in a mobile or web client.
