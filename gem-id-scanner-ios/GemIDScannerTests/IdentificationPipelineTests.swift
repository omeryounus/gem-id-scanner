import Testing
@testable import GemIDScanner

struct ConfidenceCalibrationTests {
    @Test func identityLeavesScoresAlone() {
        #expect(ConfidenceCalibration.identity.apply(0.83) == 0.83)
    }

    @Test func interpolatesBetweenPoints() {
        let json = #"{"model":"m","promptSHA256":"p","points":[[0.0,0.0],[0.9,0.6],[1.0,0.7]]}"#
        let map = ConfidenceCalibration.parse(json, model: "m", promptSHA256: "p")
        #expect(abs(map.apply(0.45) - 0.3) < 1e-9)
        #expect(abs(map.apply(0.95) - 0.65) < 1e-9)
        #expect(map.apply(1.0) == 0.7)
    }

    @Test func rejectsAnotherModelOrABadMap() {
        let json = #"{"model":"m","promptSHA256":"p","points":[[0.0,0.0],[1.0,0.7]]}"#
        #expect(ConfidenceCalibration.parse(json, model: "other", promptSHA256: "p") == .identity)
        #expect(ConfidenceCalibration.parse(json, model: "m", promptSHA256: "other") == .identity)
        let decreasing = #"{"model":"m","promptSHA256":"p","points":[[0.0,0.5],[1.0,0.2]]}"#
        #expect(ConfidenceCalibration.parse(decreasing, model: "m", promptSHA256: "p") == .identity)
        #expect(ConfidenceCalibration.parse("not json", model: "m", promptSHA256: "p") == .identity)
    }
}

struct RankedIdentificationTests {
    @Test func parsesJSONInsideProse() {
        let text = """
        Here you go: {"primaryName":"Amethyst","primaryConfidence":"0.8","secondName":"Fluorite","secondConfidence":0.1,
        "visualCues":["purple"],"separatingTests":[{"testName":"Mohs","diagnosticRule":"7 vs 4"}]}
        """
        let parsed = RankedIdentification.parse(text)
        #expect(parsed?.primaryName == "Amethyst")
        #expect(parsed?.primaryConfidence == 0.8)
        #expect(parsed?.separatingTests.first?.testName == "Mohs")
    }

    @Test func rejectsNonJSON() {
        #expect(RankedIdentification.parse("I think it is amethyst") == nil)
    }
}

struct MapDraftTests {
    let stage1 = Stage1Inference(topMineralName: "Rose Quartz", score: 0.4, inferenceDurationMs: 5)

    func draft(primary: String, confidence: Double = 0.9, second: String = "", third: String = "") -> RankedIdentification {
        RankedIdentification(
            primaryName: primary, primaryConfidence: confidence,
            secondName: second, secondConfidence: second.isEmpty ? 0 : 0.05,
            thirdName: third, thirdConfidence: third.isEmpty ? 0 : 0.03,
            family: "", identifiedForm: "", visualCues: [], lookalikeTwin: "",
            reasoning: "", separatingTests: []
        )
    }

    @Test func offCatalogAnswerIsNotRelabeled() {
        // Previously this became a 0.9 "Rose Quartz" result from the color shortlist.
        let mapped = AppleVisionService.shared.mapDraft(
            draft(primary: "Diamond"), stage1: stage1, route: "cloud_vision",
            modelVersion: "", photoLeftDevice: true, calibration: .identity
        )
        #expect(mapped == nil)
    }

    @Test func onDeviceAnswersAreCappedAndDuplicatesDropped() {
        let mapped = AppleVisionService.shared.mapDraft(
            draft(primary: "Amethyst", confidence: 0.95, second: "Amethyst", third: "Fluorite"),
            stage1: stage1, route: "on_device",
            modelVersion: "", photoLeftDevice: false, calibration: .identity
        )
        #expect(mapped?.score == 0.70)
        #expect(mapped?.candidate2Name == nil)
        #expect(mapped?.candidate3Name == "Fluorite")
    }
}

struct MergeTests {
    let database = MineralDatabase.shared

    @Test func shortlistResultHasNoInventedCandidates() {
        let stage1 = Stage1Inference(topMineralName: "Amethyst", score: 0.5, inferenceDurationMs: 5)
        let stage2 = AppleVisionService.shared.unavailableShortlist(stage1: stage1, explanation: "Offline.")
        let result = IdentificationCoordinator.mergeTwoStagePredictions(
            stage1: stage1, stage2: stage2, qualityNotice: nil, database: database
        )
        #expect(result.candidates.count == 1)
        #expect(result.candidates.first?.mineralName == "Amethyst")
        #expect(!result.consumedCloudScan)
    }

    @Test func cloudVisionKeepsGeminiRanking() {
        let stage1 = Stage1Inference(topMineralName: "Rose Quartz", score: 0.6, inferenceDurationMs: 5)
        let stage2 = Stage2Inference(
            topMineralName: "Rhodochrosite", score: 0.8, reasoning: "",
            candidate2Name: "Rose Quartz", candidate2Score: 0.9,
            inferenceRoute: "cloud_vision", photoLeftDevice: true
        )
        let result = IdentificationCoordinator.mergeTwoStagePredictions(
            stage1: stage1, stage2: stage2, qualityNotice: nil, database: database
        )
        #expect(result.topCandidate.mineralName == "Rhodochrosite")
        #expect(result.mergedConfidence == 0.8)
        // A runner-up never outranks the top pick.
        #expect(result.candidates[1].score <= result.candidates[0].score)
        #expect(result.consumedCloudScan)
    }
}
