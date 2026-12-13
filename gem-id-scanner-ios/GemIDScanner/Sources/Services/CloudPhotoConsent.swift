import Foundation

/// The user's choice about sending specimen photos to Google Gemini.
///
/// Nothing is sent until the user has made this choice on the first-scan consent
/// sheet. It can be changed later in Settings.
public enum CloudPhotoConsent: String, Sendable {
    case undecided
    case allowed
    case declined

    public static let storageKey = "GemIDScanner_CloudPhotoConsent"

    /// Read from UserDefaults on every call, so services on any thread see the
    /// latest choice without holding app state.
    public static var current: CloudPhotoConsent {
        guard let raw = UserDefaults.standard.string(forKey: storageKey),
              let value = CloudPhotoConsent(rawValue: raw) else {
            return .undecided
        }
        return value
    }

    public static func record(_ choice: CloudPhotoConsent) {
        UserDefaults.standard.set(choice.rawValue, forKey: storageKey)
    }
}
