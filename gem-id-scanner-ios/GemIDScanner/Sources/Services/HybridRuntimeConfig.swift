import Foundation
import FirebaseRemoteConfig

/// Remote Config knobs for hybrid identification.
///
/// Defaults keep the app usable before the first fetch. Change
/// `gemini_model_name` in the Firebase console without shipping a new build.
struct HybridRuntimeSettings: Sendable {
    var geminiModelName: String
    var escalationThreshold: Double
    /// Maps Gemini's self-reported confidence to a measured hit rate. Identity
    /// until a map fitted on benchmark results is published in Remote Config.
    var calibration: ConfidenceCalibration

    static let fallback = HybridRuntimeSettings(
        geminiModelName: "gemini-3.5-flash-lite",
        escalationThreshold: 0.55,
        calibration: .identity
    )
}

/// A monotone piecewise-linear map from a model's raw confidence to a calibrated
/// probability, fitted offline (for example with isotonic regression) on the
/// accuracy benchmark for one model and prompt.
///
/// Remote Config key `confidence_calibration` holds a JSON object:
/// `{"model": "gemini-3.5-flash-lite", "promptSHA256": "...", "points": [[0.0, 0.0], [0.9, 0.62], [0.96, 0.7]]}`.
/// The map is only used when `model` and `promptSHA256` match the running model
/// and prompt, so a model swap never reuses another model's calibration.
struct ConfidenceCalibration: Sendable, Equatable {
    var points: [(raw: Double, calibrated: Double)]

    static let identity = ConfidenceCalibration(points: [])

    static func == (lhs: ConfidenceCalibration, rhs: ConfidenceCalibration) -> Bool {
        lhs.points.count == rhs.points.count
            && zip(lhs.points, rhs.points).allSatisfy { $0.raw == $1.raw && $0.calibrated == $1.calibrated }
    }

    func apply(_ raw: Double) -> Double {
        guard let first = points.first, let last = points.last else { return raw }
        if raw <= first.raw { return first.calibrated }
        if raw >= last.raw { return last.calibrated }
        for (lower, upper) in zip(points, points.dropFirst()) where raw <= upper.raw {
            let span = upper.raw - lower.raw
            guard span > 0 else { return upper.calibrated }
            let t = (raw - lower.raw) / span
            return lower.calibrated + t * (upper.calibrated - lower.calibrated)
        }
        return raw
    }

    /// Parses the Remote Config JSON. Returns identity for anything malformed,
    /// non-monotone, or fitted for another model or prompt.
    static func parse(_ json: String, model: String, promptSHA256: String) -> ConfidenceCalibration {
        guard let data = json.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              (object["model"] as? String) == model,
              (object["promptSHA256"] as? String) == promptSHA256,
              let rawPoints = object["points"] as? [[Double]]
        else { return .identity }
        let pairs = rawPoints.compactMap { pair -> (raw: Double, calibrated: Double)? in
            guard pair.count == 2, (0...1).contains(pair[0]), (0...1).contains(pair[1]) else { return nil }
            return (raw: pair[0], calibrated: pair[1])
        }
        guard pairs.count >= 2, pairs.count == rawPoints.count else { return .identity }
        for (a, b) in zip(pairs, pairs.dropFirst()) where b.raw <= a.raw || b.calibrated < a.calibrated {
            return .identity
        }
        return ConfidenceCalibration(points: pairs)
    }
}

enum HybridRuntimeConfig {
    private final class Gate: @unchecked Sendable {
        let lock = NSLock()
        var didPrepare = false
    }

    private static let modelKey = "gemini_model_name"
    private static let thresholdKey = "cloud_escalation_threshold"
    private static let calibrationKey = "confidence_calibration"
    private static let gate = Gate()

    /// NSLock is not allowed directly inside an async function.
    private static func claimPrepare() -> Bool {
        gate.lock.lock()
        defer { gate.lock.unlock() }
        if gate.didPrepare { return false }
        gate.didPrepare = true
        return true
    }

    static func load() async -> HybridRuntimeSettings {
        guard FirebaseBootstrap.isConfigured else { return .fallback }
        let remoteConfig = RemoteConfig.remoteConfig()
        if claimPrepare() {
            let settings = RemoteConfigSettings()
            #if DEBUG
            settings.minimumFetchInterval = 0
            #else
            settings.minimumFetchInterval = 43_200
            #endif
            remoteConfig.configSettings = settings
            remoteConfig.setDefaults([
                modelKey: HybridRuntimeSettings.fallback.geminiModelName as NSString,
                thresholdKey: HybridRuntimeSettings.fallback.escalationThreshold as NSNumber
            ])
        }

        _ = try? await remoteConfig.fetchAndActivate()

        let name = remoteConfig.configValue(forKey: modelKey).stringValue
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let threshold = remoteConfig.configValue(forKey: thresholdKey).numberValue.doubleValue
        let modelName = name.isEmpty ? HybridRuntimeSettings.fallback.geminiModelName : name
        let calibrationJSON = remoteConfig.configValue(forKey: calibrationKey).stringValue
        return HybridRuntimeSettings(
            geminiModelName: modelName,
            escalationThreshold: threshold > 0 ? min(threshold, 0.96) : HybridRuntimeSettings.fallback.escalationThreshold,
            calibration: ConfidenceCalibration.parse(
                calibrationJSON,
                model: modelName,
                promptSHA256: AppleVisionService.promptSHA256
            )
        )
    }
}
