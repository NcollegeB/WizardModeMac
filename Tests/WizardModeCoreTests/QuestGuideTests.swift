import XCTest
import CoreGraphics
import ImageIO
@testable import WizardModeCore

final class QuestGuideTests: XCTestCase {
    private let time = Date(timeIntervalSince1970: 10_000)
    private let objective = "Talk To Private Connelly in Unicorn Way"
    private let arrowBounds = CGRect(x: 0.465, y: 0.8, width: 0.07, height: 0.09)
    private func line(_ text: String, x: CGFloat = 0.35, y: CGFloat = 0.92,
                      width: CGFloat = 0.3, confidence: Float = 0.99) -> WizardTextLine {
        .init(text: text, confidence: confidence, bounds: CGRect(x: x, y: y, width: width, height: 0.025))
    }
    private func frame(_ elapsed: Double = 0, objective: String? = nil, talk: Bool = true,
                       extra: [WizardTextLine] = [], id: CGWindowID = 42, width: CGFloat = 1000,
                       promptNPC: String = "Private Connelly") -> WizardFrame {
        let window = WizardWindow(id: id, pid: 17, bundleID: "verified.test", title: "Wizard101",
                                  frame: CGRect(x: 0, y: 0, width: width, height: 800), isOnScreen: true)
        var lines = [line(objective ?? self.objective)] + extra
        if talk {
            lines += [line(promptNPC, x: 0.4, y: 0.65, width: 0.2),
                      line("Press 'X' to Talk", x: 0.4, y: 0.71, width: 0.2)]
        }
        return .init(window: window, capturedAt: time.addingTimeInterval(elapsed),
                     pixelWidth: 1000, pixelHeight: 800, lines: lines)
    }
    private func state(_ zone: String = QuestGuide.unicornWay, duel: String? = nil) -> GameLogState {
        var value = GameLogState(); value.zone = zone; value.duel = duel; return value
    }
    private func arrow(_ elapsed: Double, distance: Int = 5, id: CGWindowID = 42) -> QuestArrowObservation {
        .init(windowID: id, capturedAt: time.addingTimeInterval(elapsed), normalizedBounds: arrowBounds,
              distance: distance, confidence: 0.99)
    }
    private func observe(_ guide: inout QuestGuide, _ elapsed: Double, objective: String? = nil,
                         talk: Bool = true, extra: [WizardTextLine] = [],
                         state: GameLogState? = nil, arrow: QuestArrowObservation? = nil,
                         promptNPC: String = "Private Connelly") -> QuestGuidance {
        guide.observe(frame: frame(elapsed, objective: objective, talk: talk, extra: extra, promptNPC: promptNPC),
                      logState: state ?? self.state(), arrow: arrow, now: time.addingTimeInterval(elapsed))
    }
    private func proposed(_ guide: inout QuestGuide) throws -> QuestInteraction {
        XCTAssertNil(observe(&guide, 0).interaction)
        XCTAssertNil(observe(&guide, 0.3).interaction)
        return try XCTUnwrap(observe(&guide, 0.6).interaction)
    }

    func testThreeDistinctFreshFramesBeforeSameZoneInteraction() throws {
        var guide = QuestGuide(); let action = try proposed(&guide)
        XCTAssertEqual(action.npc, "Private Connelly"); XCTAssertEqual(action.key, "x")
        XCTAssertEqual(action.zone, QuestGuide.unicornWay)
        XCTAssertTrue(guide.validate(action, in: frame(0.7), logState: state(), now: time.addingTimeInterval(0.7)))
    }
    func testDuplicateAndVeryCloseFramesCannotCreateConsensus() {
        var guide = QuestGuide()
        for _ in 0..<5 { XCTAssertNil(observe(&guide, 0).interaction) }
        for t in [0.02, 0.04, 0.06, 0.08] { XCTAssertEqual(observe(&guide, t).consistentFrames, 1) }
        XCTAssertEqual(observe(&guide, 0.3).consistentFrames, 2)
        XCTAssertNotNil(observe(&guide, 0.6).interaction)
    }
    func testMissingLogStaleFrameAndFutureFrameCannotAct() {
        var guide = QuestGuide()
        XCTAssertNil(guide.observe(frame: frame(), logState: nil, now: time).interaction)
        for t in [-2.0, 1.0] {
            let result = guide.observe(frame: frame(t), logState: state(), now: time)
            XCTAssertNil(result.interaction); XCTAssertEqual(result.consistentFrames, 0)
        }
    }
    func testObjectiveZoneWindowAndLongGapResetConsensus() {
        var guide = QuestGuide()
        _ = observe(&guide, 0); _ = observe(&guide, 0.3)
        XCTAssertEqual(observe(&guide, 0.6, objective: "Talk To Ceren Nightchant").consistentFrames, 1)
        XCTAssertEqual(observe(&guide, 3).consistentFrames, 1)
        let changed = guide.observe(frame: frame(3.3, id: 99), logState: state(), now: time.addingTimeInterval(3.3))
        XCTAssertEqual(changed.consistentFrames, 1)
        XCTAssertEqual(observe(&guide, 3.6, state: state("WizardCity/WC_Hub")).consistentFrames, 1)
    }
    func testClippedUnknownAndCrossZoneObjectivesOnlyGuide() {
        for text in ["Talk To Private ConrC", "Talk To Private Connelly in Krokotopia",
                     "Talk To Boris Tallstaff in Wizard City Library", "Go To Shopping District"] {
            var guide = QuestGuide()
            for t in [0.0, 0.3, 0.6] { XCTAssertNil(observe(&guide, t, objective: text).interaction) }
        }
        var guide = QuestGuide()
        for t in [0.0, 0.3, 0.6] {
            XCTAssertNil(observe(&guide, t, state: state("WizardCity/WC_Hub")).interaction)
        }
        XCTAssertNil(observe(&guide, 0.9, state: state("Krokotopia/Hub")).interaction)
    }
    func testWrongNPCOrUnrelatedNearbyPromptNeverInteract() {
        var guide = QuestGuide()
        for t in [0.0, 0.3, 0.6] {
            XCTAssertNil(observe(&guide, t, promptNPC: "Ceren Nightchant").interaction)
        }
        guide.reset()
        for t in [1.0, 1.3, 1.6] {
            let result = observe(&guide, t, talk: false,
                extra: [line("Private Connelly", x: 0.05, y: 0.2, width: 0.2),
                        line("Press X to Talk", x: 0.4, y: 0.71, width: 0.2)])
            XCTAssertNil(result.interaction)
        }
    }
    func testTalkPromptItselfMustBeStableAcrossThreeFrames() {
        var guide = QuestGuide()
        for t in [0.0, 0.3, 0.6] { XCTAssertNil(observe(&guide, t, talk: false).interaction) }
        XCTAssertNil(observe(&guide, 0.9).interaction)
        XCTAssertNil(observe(&guide, 1.2).interaction)
        XCTAssertNotNil(observe(&guide, 1.5).interaction)
    }
    func testCombatOrVisibleMenuClearsPendingAction() throws {
        for excluded in ["Crown Shop", "Team Up", "Press X to Enter", "Pass"] {
            var guide = QuestGuide(); let old = try proposed(&guide)
            let next = observe(&guide, 0.9, extra: [line(excluded, y: 0.4)])
            XCTAssertNil(next.interaction); XCTAssertEqual(next.consistentFrames, 0)
            XCTAssertFalse(guide.validate(old, in: frame(1), logState: state(), now: time.addingTimeInterval(1)))
        }
        var guide = QuestGuide(); _ = try proposed(&guide)
        XCTAssertEqual(observe(&guide, 0.9, state: state(duel: "local-duel")).consistentFrames, 0)
    }
    func testAttemptIsNotRepeatedByResetOrUnchangedPrompt() throws {
        var guide = QuestGuide(); let action = try proposed(&guide); guide.didAttempt(action)
        XCTAssertNil(observe(&guide, 0.9).interaction)
        guide.reset()
        for t in [1.0, 1.3, 1.6] { XCTAssertNil(observe(&guide, t).interaction) }
        for t in [2.0, 2.3] {
            XCTAssertNil(observe(&guide, t, objective: "Talk To Ceren Nightchant", promptNPC: "Ceren Nightchant").interaction)
        }
        XCTAssertEqual(observe(&guide, 2.6, objective: "Talk To Ceren Nightchant", promptNPC: "Ceren Nightchant").interaction?.npc,
                       "Ceren Nightchant")
    }
    func testFinalValidationRejectsContextResizePromptChangeAndExpiry() throws {
        var guide = QuestGuide(); let action = try proposed(&guide)
        XCTAssertFalse(guide.validate(action, in: frame(0.7, id: 99), logState: state(), now: time.addingTimeInterval(0.7)))
        XCTAssertFalse(guide.validate(action, in: frame(0.7, width: 1200), logState: state(), now: time.addingTimeInterval(0.7)))
        XCTAssertFalse(guide.validate(action, in: frame(0.7, talk: false), logState: state(), now: time.addingTimeInterval(0.7)))
        XCTAssertFalse(guide.validate(action, in: frame(0.7), logState: state("WizardCity/WC_Hub"), now: time.addingTimeInterval(0.7)))
        XCTAssertFalse(guide.validate(action, in: frame(2.2), logState: state(), now: time.addingTimeInterval(2.2)))
    }
    func testExpiredUnattemptedProposalRefreshesOnlyOnNewConsistentFrame() throws {
        var guide = QuestGuide(); let old = try proposed(&guide)
        for t in [0.9, 1.2, 1.5, 1.8] { XCTAssertEqual(observe(&guide, t).interaction?.id, old.id) }
        let fresh = try XCTUnwrap(observe(&guide, 2.2).interaction)
        XCTAssertNotEqual(fresh.id, old.id)
        XCTAssertFalse(guide.validate(old, in: frame(2.3), logState: state(), now: time.addingTimeInterval(2.3)))
        XCTAssertTrue(guide.validate(fresh, in: frame(2.3), logState: state(), now: time.addingTimeInterval(2.3)))
    }
    func testDistanceTrendAndConflictingDistanceHoldInteraction() {
        var guide = QuestGuide(); var result: QuestGuidance?
        for (t, distance) in [(0.0, 110), (0.3, 107), (0.6, 104)] {
            result = observe(&guide, t, talk: false, arrow: arrow(t, distance: distance))
        }
        XCTAssertEqual(result?.distance, 104); XCTAssertEqual(result?.distanceTrend, .closer)
        XCTAssertNil(result?.interaction)
        for t in [0.9, 1.2, 1.5] { result = observe(&guide, t, arrow: arrow(t, distance: 104)) }
        XCTAssertNil(result?.interaction); XCTAssertTrue(result?.summary.contains("disagree") == true)
    }
    func testArrowMustComeFromExactWindowAndCapture() {
        var guide = QuestGuide()
        XCTAssertEqual(observe(&guide, 0, arrow: arrow(0, id: 99)).consistentFrames, 0)
        XCTAssertEqual(observe(&guide, 0.3, arrow: arrow(0)).consistentFrames, 0)
    }
    func testVerifiedUnicornWayEnemyObjectivesProduceGuidanceAndNoMovement() {
        for enemy in ["Lost Souls", "Skeletal Pirate", "Skeletal Pirates"] {
            var guide = QuestGuide(); var result: QuestGuidance?
            for t in [0.0, 0.3, 0.6] {
                result = observe(&guide, t, objective: "Defeat \(enemy) in Unicorn Way (0/2)", talk: false)
            }
            XCTAssertNil(result?.interaction); XCTAssertTrue(result?.summary.contains("Approach them manually") == true)
        }
    }

    private func arrowImage(yellow: Bool = true) throws -> CGImage {
        let width = 1000, height = 800
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        // Upward arrow silhouette with a rectangular stem, top-left pixel coordinates.
        for y in 0..<height {
            for x in 0..<width {
                let nx = Double(x) / Double(width), ny = Double(y) / Double(height)
                let inStem = (0.48...0.52).contains(nx) && (0.84...0.9).contains(ny)
                let inHead = (0.79...0.84).contains(ny) && abs(nx - 0.5) <= (ny - 0.79) * 1.2
                let p = (y * width + x) * 4
                if inStem || inHead { bytes[p] = yellow ? 255 : 80; bytes[p + 1] = yellow ? 240 : 80 }
                bytes[p + 3] = 255
            }
        }
        let data = Data(bytes) as CFData
        let provider = try XCTUnwrap(CGDataProvider(data: data))
        return try XCTUnwrap(CGImage(width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 32,
            bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
            provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent))
    }
    func testArrowDistanceRequiresYellowBodyAndUniqueEnclosedNumericLine() throws {
        let number = line("104", x: 0.49, y: 0.83, width: 0.02)
        let image = try arrowImage()
        XCTAssertEqual(QuestArrowVision.observe(image: image, windowID: 42, capturedAt: time, lines: [number])?.distance, 104)
        XCTAssertNil(QuestArrowVision.observe(image: try arrowImage(yellow: false), windowID: 42, capturedAt: time, lines: [number]))
        XCTAssertNil(QuestArrowVision.observe(image: image, windowID: 42, capturedAt: time, lines: [number, number]))
        XCTAssertNil(QuestArrowVision.observe(image: image, windowID: 42, capturedAt: time,
                                             lines: [line("104", x: 0.2, y: 0.83, width: 0.02)]))
    }
    func testSavedHUDDistanceWhenFixtureIsProvided() throws {
        guard let path = ProcessInfo.processInfo.environment["WIZARD_QUEST_FIXTURE"] else {
            throw XCTSkip("Set WIZARD_QUEST_FIXTURE to a local image for the read-only OCR regression.")
        }
        let source = try XCTUnwrap(CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil))
        let image = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
        let lines = try WindowVision.recognize(image)
        let observed = QuestArrowVision.observe(image: image, windowID: 42, capturedAt: time, lines: lines)
        if ProcessInfo.processInfo.environment["WIZARD_QUEST_REJECT"] == "1" {
            XCTAssertNil(observed, "Occluded or ambiguous arrow must be rejected")
            return
        }
        let arrow = try XCTUnwrap(observed)
        XCTAssertEqual(arrow.distance, Int(ProcessInfo.processInfo.environment["WIZARD_QUEST_DISTANCE"] ?? "104"))
        print("Observed local HUD arrow distance: \(arrow.distance), bounds: \(arrow.normalizedBounds)")
    }
}
