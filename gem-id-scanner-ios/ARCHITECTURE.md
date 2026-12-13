# System Architecture & Technical Specifications 🏛️

**Gem ID Scanner** is a SwiftUI and SwiftData iOS app. Stage 1 is an on-device color shortlist. Stage 2 calls Firebase AI Logic at runtime: Gemini looks at the photo when the user has allowed photo sharing, and Apple's Foundation Model ranks a color brief only when Gemini cannot answer or photo sharing is off. This document matches the code. The catalog holds about 60 species.

---

## 1. Architectural Overview

The application follows an **MVVM + Coordinator** architectural pattern with unidirectional state flow and decoupled services:

```
┌────────────────────────────────────────────────────────────────────────┐
│                              SwiftUI Layer                             │
│  [CameraHomeView]    [ResultView]    [CollectionView]   [SettingsView] │
│          │                │                 │                  │       │
└──────────┼────────────────┼─────────────────┼──────────────────┼───────┘
           ▼                ▼                 ▼                  ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        Coordinators & Managers                         │
│  [IdentificationCoordinator]   [ScanAllowanceManager]  [StoreKitService]│
└──────────┬──────────────────────────────────┬──────────────────────────┘
           │                                  │
           ▼                                  ▼
┌──────────────────────────────────────┐  ┌──────────────────────────────┐
│       Dual-Engine Inference          │  │       Persistence Layer      │
│  ┌────────────────────────────────┐  │  │  ┌────────────────────────┐  │
│  │ Stage 1: color histogram       │  │  │  │ SwiftData ModelContext │  │
│  │ shortlist (not a language model)│  │  │  │ (SpecimenRecord)       │  │
│  └────────────────────────────────┘  │  │  └────────────────────────┘  │
│  ┌────────────────────────────────┐  │  │  ┌────────────────────────┐  │
│  │ Stage 2: Firebase AI Logic     │  │  │  │ Correction queue       │  │
│  │ on-device text, Gemini image   │  │  │  │ labels → Firestore     │  │
│  └────────────────────────────────┘  │  │  └────────────────────────┘  │
└──────────────────────────────────────┘  └──────────────────────────────┘
```

---

## 2. Two-Stage Hybrid Identification Pipeline

The two stages run in sequence. Stage 1 never calls a language model. Stage 2 always goes through Firebase AI Logic when a real `GoogleService-Info.plist` is in the app bundle. Without that file the app keeps the color shortlist and says why.

A scan makes one model call in the normal case.

1. **Quality gate.** A blurry or dark photo stops before any model call. The user can retake it or choose Scan Anyway.
2. **Photo consent.** Before the first scan, a sheet asks whether photos may be sent to Google Gemini through Firebase AI Logic. The choice is stored and can be changed in Settings.
3. **Gemini vision.** With consent, the JPEG (downscaled to 1536 px on the long edge) goes to Gemini with a response schema that limits species names to the catalog. A name that still does not resolve to a catalog species is treated as no answer.
4. **Fallback.** Without consent, or when Gemini fails, Firebase AI Logic's hybrid session ranks a measured color sentence on device. No photo is attached there. If that also gives no catalog answer, the app shows the color shortlist with no scores on the lookalikes.

Only a scan that reached a cloud model counts against the free daily allowance. `cloud_escalation_threshold` (Remote Config) is still read by the Chrome app and is not used on iOS.

```
[Captured Frame / Photo]
          │
          ▼
[Camera Quality Gate] ── poor photo → Retake or Scan Anyway
          │
          ▼
[Stage 1: on-device color histogram shortlist]
          │
          ▼
[Photo sharing allowed?]
     │ yes                         │ no
     ▼                             │
[Gemini vision, catalog schema]    │
     │ catalog answer              │
     │ → that rank                 ▼
     └── no answer ──→ [hybrid session, color brief only]
                                   │
                                   ├── catalog answer → that rank (capped at 70% on device)
                                   └── none → color shortlist
                   │
                   ▼
        [IdentificationCoordinator merge, cap 96%]
                   │
          ┌────────┴────────┐
          ▼                 ▼
   [ResultView]     [BestGuessesView]
```

The cloud model name defaults to `gemini-3.5-flash-lite`. Change `gemini_model_name` in Remote Config to move it, including to `gemini-4-hydrogen`, without a new build. App Check is installed before `FirebaseApp.configure()`. Debug builds use the App Check debug provider. Release builds use App Attest, or DeviceCheck when App Attest is unavailable.

---

## 3. Confidence Bands & Scientific Ceiling

Non-destructive optical imaging cannot determine internal chemical bonding or isotropic refractive indexes with absolute 100% certainty (which requires X-ray diffraction, electron microprobes, or refractometers). The system enforces an absolute gemological confidence ceiling of **96% (0.96)**.

| Band | Range | Description | Primary UI Screen |
| :--- | :--- | :--- | :--- |
| **Confirmed Match** | `85% – 96%` | Stage 1 and Stage 2 strongly agree on primary species and crystal habit. | [`ResultView.swift`](GemIDScanner/Sources/Views/ResultView.swift) |
| **Likely Match** | `55% – 84%` | High probability match, but visual lookalikes share significant color/habit overlap. | [`ResultView.swift`](GemIDScanner/Sources/Views/ResultView.swift) or [`BestGuessesView.swift`](GemIDScanner/Sources/Views/BestGuessesView.swift) |
| **Best Guesses** | `< 55%` | High visual ambiguity (e.g. tumbled blue minerals, opaque black stones). Requires diagnostic physical tests. | [`BestGuessesView.swift`](GemIDScanner/Sources/Views/BestGuessesView.swift) |

### Merge Heuristic Algorithm

Let $C_1$ and $M_1$ be the Stage 1 color-shortlist score and name, and $C_2$ and $M_2$ the Stage 2 score and name. An on-device text rank is capped at 0.70 before the merge, because that model never saw the photo. Cloud vision is capped at 0.96.

1. **Gemini saw the photo** (`cloud_vision`): merged = min(C2, 0.96) and the primary name is $M_2$. The color shortlist does not change a vision answer.
2. **Text rank or shortlist, same species as Stage 1**: merged = min(0.35 * C1 + 0.65 * C2, 0.96).
3. **Text rank, different species**: merged = min(min(C1, C2), 0.78). The primary name is whichever stage scored higher.

Runner-up candidates are only names a model returned with a score, and never score above the top pick. Catalog lookalikes are shown separately without a percentage.

### Confidence calibration

Gemini's confidence is its own estimate, not a measured accuracy. Remote Config key `confidence_calibration` can hold a JSON map from raw to calibrated confidence, built from a labeled benchmark:

```json
{"model": "gemini-3.5-flash-lite", "promptSHA256": "<AppleVisionService.promptSHA256>", "points": [[0.0, 0.0], [0.8, 0.6], [0.96, 0.85]]}
```

The app applies it only when the model name and prompt hash match the running build, and when the points rise steadily. Otherwise it uses raw confidence. Until a map is published, the confidence bands above are the model's self-report.

---

## 4. Specimen Vault & SwiftData Persistence

The user's personal rock and mineral collection is stored persistently using Apple's modern **SwiftData** framework:

```swift
@Model
public final class SpecimenRecord {
    @Attribute(.unique) public var id: UUID
    @Attribute(.externalStorage) public var photoData: Data?
    public var mineralName: String
    public var confidence: Double
    public var confidenceBandRaw: String
    public var dateAdded: Date
    public var notes: String
    public var weightGrams: Double?
    public var originSource: String?
    public var form: String              // "Rough", "Tumbled", "Faceted", "Geode"
    public var isFavorite: Bool
    public var userConfirmed: Bool
    public var customTags: [String]
}
```

- `@Attribute(.externalStorage)` offloads high-resolution photo bytes to disk, maintaining SwiftData SQLite indexing performance.
- Free tier limit (20 specimens) is checked dynamically by `ScanAllowanceManager` before inserting new records.

---

## 5. Offline Correction Feedback Loop

When a user selects *"None of these match"* or overrides a prediction:
1. `CorrectionFeedbackService` creates a `MineralCorrectionItem`:
   - Predicted Mineral + Confidence Score
   - User Corrected Mineral
   - Field observations & Diagnostic Notes
   - Timestamp & UUID
2. The item is saved to local device storage (`UserDefaults` JSON array) for offline resilience.
3. From [`CorrectionQueueView.swift`](GemIDScanner/Sources/Views/CorrectionQueueView.swift) the user can sync the queue. If Firebase is configured and **Contribute to AI Improvement** is on, `CorrectionCloudSync` signs in with anonymous Authentication and writes `corrections/{id}` in Firestore. The document holds labels only. Photo bytes stay on the device. Rules are in [`firebase/firestore.rules`](../gem-id-scanner-backend/firebase/firestore.rules).
4. Nothing syncs unless Firebase is configured and **Contribute to AI Improvement** is on. Only the corrections Firestore accepted are marked synced. A local zip export can still include the JPEGs. That file never leaves the device unless the user shares it.

---

## 6. StoreKit 2 Monetization & Allowance Subsystem

The subscription model is managed natively through `StoreKit 2`:

- **Subscription Tiers**:
  - `com.gemidscanner.pro.monthly` ($4.99/mo)
  - `com.gemidscanner.pro.annual` ($29.99/yr with 3-day free trial)
  - `com.gemidscanner.pro.lifetime` ($69.99 single purchase)
- **Allowance Rules**:
  - **Free Tier**: 5 scans per calendar day. Resets automatically at 00:00 midnight local time. Maximum 20 saved collection specimens.
  - **Pro Tier**: Unlimited scans, unlimited collection storage, high-res certificate exports, offline database inspection.
- **Transaction Listener**: Background task listens to `Transaction.updates` for family sharing, revocations, and external subscription updates.

---

## 7. Diagnostic Testing Framework

The built-in gemological database specifies physical tests for visual lookalikes:

| Diagnostic Test | Tool Required | Diagnostic Example |
| :--- | :--- | :--- |
| **Mohs Scratch Test** | Hardness picks / Quartz point | Calcite ($H=3$) is scratched by copper coin; Quartz ($H=7$) scratches glass. |
| **Streak Plate** | Unglazed porcelain tile | Pyrite yields a greenish-black streak; Gold yields a golden yellow streak. |
| **UV Fluorescence** | 365nm / 254nm UV light | Sodalite exhibits bright orange fluorescence under LWUV; Lapis Lazuli remains inert. |
| **Specific Gravity** | Hydrostatic balance | Topaz ($SG \approx 3.53$) sinks faster than Quartz ($SG \approx 2.65$) in heavy liquids. |
| **Acid Reaction** | 10% Dilute HCl | Calcite effervesces vigorously; Dolomite reacts only in powdered form. |
