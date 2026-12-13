import Foundation
import UIKit
import FirebaseAILogic
import FirebaseCore

/// Stage 2 identification through Firebase AI Logic.
///
/// On-device hybrid inference only accepts text, so a capable iPhone ranks the
/// measured color brief with Apple's Foundation Model and the photo stays on
/// the device. Image prompts, and devices that cannot run the on-device model,
/// use cloud Gemini through the same Firebase AI Logic client.
enum HybridIdentificationService {
    @available(iOS 26.4, *)
    struct OnDeviceRank: Sendable {
        var draft: MineralIdentificationDraft
        var modelVersion: String
    }

    struct CloudRank: Sendable {
        var text: String
        var modelVersion: String
    }

    /// Prefer the on-device model. The SDK falls back to cloud text if it cannot.
    @available(iOS 26.4, *)
    static func rankFromMeasurements(
        modelName: String,
        instructions: String,
        userPrompt: String
    ) async throws -> OnDeviceRank {
        let ai = makeAI()
        let systemModel = FirebaseAI.SystemLanguageModel.default
        let cloudModel = ai.geminiModel(name: modelName)
        let session = ai.generativeModelSession(
            model: .hybridModel(primary: systemModel, secondary: cloudModel),
            instructions: instructions
        )
        let response = try await session.respond(
            to: userPrompt,
            generating: MineralIdentificationDraft.self
        )
        return OnDeviceRank(
            draft: response.content,
            modelVersion: response.rawResponse.modelVersion
        )
    }

    /// Cloud Gemini sees the specimen photo. This is the first and usually the
    /// only model call for a scan.
    ///
    /// The response schema limits the three names to catalog species, so the
    /// model cannot answer with a name the app would have to guess at.
    static func rankFromPhoto(
        modelName: String,
        instructions: String,
        userPrompt: String,
        image: UIImage,
        catalogNames: [String]
    ) async throws -> CloudRank {
        let ai = makeAI()
        let model = ai.generativeModel(
            modelName: modelName,
            generationConfig: GenerationConfig(
                temperature: 0.2,
                responseMIMEType: "application/json",
                responseSchema: identificationSchema(catalogNames: catalogNames)
            ),
            systemInstruction: ModelContent(role: "system", parts: instructions)
        )
        let upload = image.downscaledForUpload(maxDimension: 1536)
        let response = try await model.generateContent(userPrompt, upload)
        guard let text = response.text, !text.isEmpty else {
            throw NSError(
                domain: "HybridIdentificationService",
                code: 422,
                userInfo: [NSLocalizedDescriptionKey: "Gemini returned an empty identification."]
            )
        }
        return CloudRank(text: text, modelVersion: response.modelVersion)
    }

    /// Limited-use App Check tokens let the App Check replay protection setting
    /// reject a token that is captured and reused against the Gemini endpoint.
    private static func makeAI() -> FirebaseAI {
        FirebaseAI.firebaseAI(backend: .googleAI(), useLimitedUseAppCheckTokens: true)
    }

    static func identificationSchema(catalogNames: [String]) -> Schema {
        let names = Schema.enumeration(values: catalogNames)
        let confidence = Schema.double(minimum: 0, maximum: 0.96)
        return Schema.object(
            properties: [
                "primaryName": names,
                "primaryConfidence": confidence,
                "secondName": names,
                "secondConfidence": confidence,
                "thirdName": names,
                "thirdConfidence": confidence,
                "family": .string(),
                "identifiedForm": .string(),
                "visualCues": .array(items: .string()),
                "lookalikeTwin": .string(),
                "reasoning": .string(),
                "separatingTests": .array(items: .object(properties: [
                    "testName": .string(),
                    "diagnosticRule": .string()
                ]))
            ],
            optionalProperties: [
                "secondName", "secondConfidence", "thirdName", "thirdConfidence",
                "family", "identifiedForm", "visualCues", "lookalikeTwin", "separatingTests"
            ]
        )
    }

    static func ranOnDevice(_ modelVersion: String) -> Bool {
        let version = modelVersion.lowercased()
        return version.contains("apple-foundation-models") || version.contains("system-language-model")
    }
}

extension UIImage {
    /// A copy whose long edge is at most `maxDimension` pixels. Smaller images come
    /// back unchanged. Gemini does not need a 12 MP photo, and a smaller upload is
    /// faster and cheaper.
    func downscaledForUpload(maxDimension: CGFloat) -> UIImage {
        let pixelWidth = size.width * scale
        let pixelHeight = size.height * scale
        let longEdge = max(pixelWidth, pixelHeight)
        guard longEdge > maxDimension, longEdge > 0 else { return self }
        let factor = maxDimension / longEdge
        let target = CGSize(width: (pixelWidth * factor).rounded(), height: (pixelHeight * factor).rounded())
        let format = UIGraphicsImageRendererFormat.default()
        format.scale = 1
        format.opaque = true
        return UIGraphicsImageRenderer(size: target, format: format).image { _ in
            draw(in: CGRect(origin: .zero, size: target))
        }
    }
}
