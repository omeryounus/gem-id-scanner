import Foundation
import UIKit
import SwiftUI

/// Orchestrates the two-stage visual identification pipeline:
/// - Stage 1: Fast on-device color-based shortlist
/// - Stage 2: Firebase AI Logic. Gemini sees the photo. Apple Intelligence
///   ranks the color brief and is kept only when Gemini does not answer.
///
/// Merge Rules:
/// - Gemini saw the photo (`cloud_vision`): its catalog answer is used as is, with its
///   confidence passed through the Remote Config calibration map and capped at 96%.
///   The color shortlist does not change it.
/// - Text rank or shortlist, agreeing with Stage 1: weighted average (0.35 Stage 1,
///   0.65 Stage 2), capped at 96%.
/// - Text rank disagreeing with Stage 1: the lower of the two scores, capped at 78%.
/// - Runner-up candidates are only ones a model returned with a score. Catalog
///   lookalikes are shown separately, without a percentage.
@MainActor
public final class IdentificationCoordinator: ObservableObject {
    public static let shared = IdentificationCoordinator()
    
    @Published public var isAnalyzing = false
    @Published public var analysisStep: AnalysisProgressStep = .idle
    @Published public var lastResult: IdentificationResult?
    @Published public var errorMessage: String?
    
    public enum AnalysisProgressStep: Equatable, Sendable {
        case idle
        case assessingQuality
        case runningStage1OnDevice
        case runningStage2OnDevice
        case mergingConfidence
        case complete
        
        public var title: String {
            switch self {
            case .idle: return "Ready"
            case .assessingQuality: return "Evaluating image lighting & sharpness..."
            case .runningStage1OnDevice: return "Building an on-device color shortlist..."
            case .runningStage2OnDevice: return "Sending the photo to Gemini through Firebase AI Logic..."
            case .mergingConfidence: return "Merging two-stage predictions & calculating confidence..."
            case .complete: return "Identification Complete"
            }
        }
    }
    
    private let coreMLService: CoreMLClassifierService
    private let appleVisionService: AppleVisionService
    private let database: MineralDatabase
    
    public init(
        coreMLService: CoreMLClassifierService = .shared,
        appleVisionService: AppleVisionService = .shared,
        database: MineralDatabase = .shared
    ) {
        self.coreMLService = coreMLService
        self.appleVisionService = appleVisionService
        self.database = database
    }
    
    /// Executes the complete end-to-end identification workflow.
    ///
    /// Throws `IdentificationError.poorImageQuality` before any model call when the
    /// photo is too dark, too bright or blurry, unless `allowLowQuality` is set.
    public func identify(image: UIImage, allowLowQuality: Bool = false) async throws -> IdentificationResult {
        isAnalyzing = true
        errorMessage = nil
        defer { isAnalyzing = false }
        
        // 1. Quality Check
        analysisStep = .assessingQuality
        let qualityAssessment = CameraService.evaluateImageQuality(image: image)
        if !qualityAssessment.isAcceptable && !allowLowQuality {
            analysisStep = .idle
            throw IdentificationError.poorImageQuality(qualityAssessment.summary ?? "The photo is hard to read.")
        }
        
        // 2. Stage 1 On-Device Optical Analyzer (<100ms)
        analysisStep = .runningStage1OnDevice
        let stage1: Stage1Inference
        do {
            stage1 = try await coreMLService.classify(image: image)
        } catch {
            analysisStep = .idle
            throw error
        }
        
        // 3. Stage 2 Firebase AI Logic (cloud vision first, on-device text rank as fallback)
        analysisStep = .runningStage2OnDevice
        let stage2: Stage2Inference
        do {
            stage2 = try await withThrowingTaskGroup(of: Stage2Inference.self) { group in
                group.addTask {
                    try await self.appleVisionService.analyzeSecondOpinion(image: image, stage1: stage1)
                }
                group.addTask {
                    try await Task.sleep(nanoseconds: 45_000_000_000)
                    throw NSError(domain: "IdentificationCoordinator", code: 408, userInfo: [NSLocalizedDescriptionKey: "Firebase AI Logic timed out after 45 seconds."])
                }
                guard let first = try await group.next() else {
                    throw NSError(domain: "IdentificationCoordinator", code: 500, userInfo: [NSLocalizedDescriptionKey: "No result returned from on-device vision analysis."])
                }
                group.cancelAll()
                return first
            }
        } catch {
            stage2 = appleVisionService.unavailableShortlist(
                stage1: stage1,
                explanation: "Firebase AI Logic did not finish. \(error.localizedDescription)"
            )
        }
        
        // 4. Two-Stage Confidence Merge Logic
        analysisStep = .mergingConfidence
        
        let result = Self.mergeTwoStagePredictions(
            stage1: stage1,
            stage2: stage2,
            qualityNotice: qualityAssessment.summary,
            database: database
        )
        
        self.lastResult = result
        self.analysisStep = .complete
        
        return result
    }
    
    // MARK: - Two-Stage Merge Engine
    nonisolated static func mergeTwoStagePredictions(
        stage1: Stage1Inference,
        stage2: Stage2Inference,
        qualityNotice: String?,
        database: MineralDatabase
    ) -> IdentificationResult {
        let name1 = stage1.topMineralName.trimmingCharacters(in: .whitespacesAndNewlines)
        let name2 = stage2.topMineralName.trimmingCharacters(in: .whitespacesAndNewlines)
        
        let doesAgree = name1.caseInsensitiveCompare(name2) == .orderedSame
        // Stage 1 only measures colour. When Gemini has examined the photograph,
        // its ranking is the stronger evidence, so the colour shortlist must not
        // drag its confidence down or replace its runner-up candidates.
        let geminiSawPhoto = stage2.inferenceRoute == "cloud_vision" && !name2.isEmpty
        let trustStage2Ranking = doesAgree || geminiSawPhoto
        let mergedScore: Double
        let primaryName: String

        if geminiSawPhoto {
            mergedScore = min(stage2.score, 0.96)
            primaryName = name2
        } else if doesAgree {
            // Agreement: weighted average favoring Stage 2, capped at 96%
            let weighted = (stage1.score * 0.35) + (stage2.score * 0.65)
            mergedScore = min(weighted, 0.96)
            primaryName = name1
        } else {
            // Disagreement: the higher-scoring stage is primary, with confidence
            // lowered to the smaller of the two scores and capped at 78%.
            let lowerScore = min(stage1.score, stage2.score)
            mergedScore = min(lowerScore, 0.78)
            primaryName = stage2.score >= stage1.score ? name2 : name1
        }
        
        let primaryMineral = database.find(byName: primaryName)
        
        // Build the candidate list from model output only. No placeholder names
        // and no invented percentages.
        var candidateList: [CandidateItem] = []
        
        // Candidate #1
        candidateList.append(CandidateItem(
            mineralName: primaryName,
            score: mergedScore,
            keyCharacteristics: primaryMineral?.colorRange ?? [],
            separatingTestSummary: primaryMineral?.ruleOutTests.first,
            ruleInAction: "Inspect Mohs hardness (\(primaryMineral?.mohsHardness ?? "6-7")) and streak."
        ))
        
        // Candidate #2
        var secondaryName: String?
        var secondaryScore: Double?
        if !trustStage2Ranking {
            // The two stages disagree; the other stage's pick is the runner-up,
            // scored with what that stage returned.
            secondaryName = (primaryName == name1) ? name2 : name1
            secondaryScore = min(min(stage1.score, stage2.score), mergedScore)
        } else if let s2c2 = stage2.candidate2Name, !s2c2.isEmpty,
                  s2c2.caseInsensitiveCompare(primaryName) != .orderedSame,
                  let s2Score = stage2.candidate2Score {
            secondaryName = s2c2
            secondaryScore = min(s2Score, mergedScore)
        }
        
        if let secondaryName, let secondaryScore,
           secondaryName.caseInsensitiveCompare(primaryName) != .orderedSame {
            let secondaryMineral = database.find(byName: secondaryName)
            candidateList.append(CandidateItem(
                mineralName: secondaryName,
                score: secondaryScore,
                keyCharacteristics: secondaryMineral?.colorRange ?? [],
                separatingTestSummary: secondaryMineral?.ruleOutTests.first ?? primaryMineral?.topLookalikes.first?.separatingTest,
                ruleInAction: "Perform diagnostic scratch test against \(primaryName)."
            ))
        }
        
        // Candidate #3: only a model-returned name with its score.
        if trustStage2Ranking,
           let s2c3 = stage2.candidate3Name, !s2c3.isEmpty,
           let s3Score = stage2.candidate3Score,
           !candidateList.contains(where: { $0.mineralName.caseInsensitiveCompare(s2c3) == .orderedSame }) {
            let tertiaryMineral = database.find(byName: s2c3)
            candidateList.append(CandidateItem(
                mineralName: s2c3,
                score: min(s3Score, candidateList.last?.score ?? mergedScore),
                keyCharacteristics: tertiaryMineral?.colorRange ?? [],
                separatingTestSummary: tertiaryMineral?.ruleOutTests.first,
                ruleInAction: "Inspect cleavage geometry and acid reactivity."
            ))
        }
        
        // Separating tests compilation
        var tests: [String] = []
        if !stage2.suggestedTests.isEmpty {
            tests.append(contentsOf: stage2.suggestedTests)
        }
        if let pMin = primaryMineral {
            for test in pMin.ruleOutTests where !tests.contains(test) {
                tests.append(test)
            }
            for lookalike in pMin.topLookalikes.prefix(2) {
                let lookalikeStr = "\(lookalike.mineralName) Distinction: \(lookalike.separatingTest)"
                if !tests.contains(lookalikeStr) {
                    tests.append(lookalikeStr)
                }
            }
        }
        if tests.isEmpty {
            tests = [
                "Mohs Scratch Test: Test against standard glass plate (Mohs 5.5).",
                "Ceramic Streak Tile: Drag across unglazed tile to observe powdered streak.",
                "Dilute Acid / Vinegar: Test 1 drop of vinegar for CO₂ fizzing."
            ]
        }
        
        let topCandidate = candidateList[0]
        
        return IdentificationResult(
            topCandidate: topCandidate,
            mergedConfidence: mergedScore,
            stage1Prediction: stage1,
            stage2Prediction: stage2,
            candidates: candidateList,
            separatingTests: tests,
            imageQualityNotice: qualityNotice
        )
    }
}

/// Errors the identification pipeline reports to the scan screen.
public enum IdentificationError: LocalizedError, Equatable, Sendable {
    case poorImageQuality(String)

    public var errorDescription: String? {
        switch self {
        case .poorImageQuality(let summary):
            return "\(summary) Retake the photo for a better result, or scan it anyway."
        }
    }
}
