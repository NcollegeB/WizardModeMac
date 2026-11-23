import XCTest
@testable import WizardModeCore

final class VisibleApproachTests: XCTestCase {
    private let clock = Date(timeIntervalSince1970: 4_000)
    private let npc = "Private Connelly"
    private var local: GameLogState {
        var s = GameLogState(); s.zone = QuestGuide.unicornWay; return s
    }

    private func scene(_ t: Double, x: CGFloat = 0.5, distance: Int? = 15, sight: Bool = true, clear: Bool = true,
                       objective: String = "Talk To Private Connelly", extra: [String] = [], id: CGWindowID = 42) -> WizardFrame {
        let time = clock.addingTimeInterval(t)
        let window = WizardWindow(id: id, pid: 71, bundleID: "fixture", title: "Wizard101",
                                  frame: CGRect(x: 20, y: 10, width: 1000, height: 650), isOnScreen: true)
        let label = CGRect(x: x - 0.055, y: 0.31, width: 0.11, height: 0.022)
        let body = CGRect(x: x - 0.035, y: 0.35, width: 0.07, height: 0.20)
        let observation = VisibleApproachSight(windowID: id, capturedAt: time, npc: npc, label: label, body: body, clearGround: clear)
        let arrow = distance.map {
            QuestArrowObservation(windowID: id, capturedAt: time,
                                  normalizedBounds: CGRect(x: 0.46, y: 0.76, width: 0.08, height: 0.08),
                                  distance: $0, confidence: 1)
        }
        let lines = [WizardTextLine(text: objective, confidence: 1, bounds: CGRect(x: 0.30, y: 0.90, width: 0.32, height: 0.025)),
                     WizardTextLine(text: npc, confidence: 1, bounds: label)] +
            extra.map { WizardTextLine(text: $0, confidence: 1, bounds: CGRect(x: 0.32, y: 0.32, width: 0.14, height: 0.025)) }
        return WizardFrame(window: window, capturedAt: time, pixelWidth: 1000, pixelHeight: 650,
                           lines: lines, questArrow: arrow, approachSight: sight ? observation : nil)
    }

    private func read(_ approach: inout VisibleApproach, _ f: WizardFrame, state: GameLogState? = nil) -> VisibleApproachDecision {
        approach.observe(frame: f, logState: state ?? local, now: f.capturedAt)
    }

    private func prepare(_ a: inout VisibleApproach, x: CGFloat = 0.5) throws -> VisibleApproachPulse {
        XCTAssertNil(read(&a, scene(0, x: x)).pulse)
        XCTAssertNil(read(&a, scene(0.2, x: x)).pulse)
        return try XCTUnwrap(read(&a, scene(0.4, x: x)).pulse)
    }

    func testOnePulseRequiresThreeDistinctStableObservationsAndFreshValidation() throws {
        for (center, key): (CGFloat, OfficialKeyAction) in [(0.29,.turnLeft), (0.50,.forward), (0.68,.turnRight)] {
            var a = VisibleApproach()
            let pulse = try prepare(&a, x: center)
            XCTAssertEqual(pulse.key, key)
            XCTAssertTrue(a.validate(pulse, in: scene(0.45, x: center), logState: local, now: clock.addingTimeInterval(0.45)))
            XCTAssertFalse(a.validate(pulse, in: scene(0.45, x: center, id: 99), logState: local, now: clock.addingTimeInterval(0.45)))
            XCTAssertFalse(a.validate(pulse, in: scene(0.45, x: center, sight: false), logState: local, now: clock.addingTimeInterval(0.45)))
        }
        var a = VisibleApproach()
        for _ in 0..<8 { XCTAssertNil(read(&a, scene(0)).pulse) }
    }

    func testNoPulseForUnknownTargetMissingBodyBlockedPathOrDoor() {
        let unsafeFrames: [(Double) -> WizardFrame] = [
            { self.scene($0, distance: nil) }, { self.scene($0, distance: 25) }, { self.scene($0, distance: 3) },
            { self.scene($0, clear: false) }, { self.scene($0, sight: false) },
            { self.scene($0, objective: "Talk to Private Conr") }, { self.scene($0, extra: ["Private Connelly"]) },
            { self.scene($0, extra: ["Press X to Talk"]) }, { self.scene($0, extra: ["Gate to Olde Town"]) },
            { self.scene($0, extra: ["Crown Shop"]) }, { self.scene($0, extra: ["Pass"]) }
        ]
        for make in unsafeFrames {
            var a = VisibleApproach()
            for t in [0.0, 0.2, 0.4, 0.6] { XCTAssertNil(read(&a, make(t)).pulse) }
        }
        for wrongState in ["other zone", "duel"] {
            var a = VisibleApproach(), s = local
            if wrongState == "duel" { s.duel = "live"; s.planning = true } else { s.zone = "WizardCity/Commons" }
            for t in [0.0, 0.2, 0.4] { XCTAssertNil(read(&a, scene(t), state: s).pulse) }
        }
    }

    func testBalancedPulseWaitsForVerifiedProgressAndAllowsUnrelatedDesktopActivity() throws {
        var a = VisibleApproach()
        let pulse = try prepare(&a)
        a.record(OfficialKeyReceipt(action: .forward, keyDownQueued: true, keyUpQueued: true, cancelled: false,
                targetChanged: false, heldMilliseconds: 80, gameEffectConfirmed: false, pointerUnchanged: false,
                foregroundUnchanged: false), for: pulse)
        XCTAssertFalse(a.validate(pulse, in: scene(0.5), logState: local, now: clock.addingTimeInterval(0.5)))
        XCTAssertNil(read(&a, scene(0.7)).pulse)
        XCTAssertNil(read(&a, scene(0.9, distance: 14)).pulse)
        XCTAssertNil(read(&a, scene(1.2, distance: 14)).pulse)
        XCTAssertEqual(read(&a, scene(1.5, distance: 14)).pulse?.key, .forward)
    }

    func testNoProgressWrongTurnAndLossOfSightLatchStop() throws {
        for test in ["unchanged", "farther", "wrong turn", "lost sight", "uncertain receipt"] {
            var a = VisibleApproach()
            let x: CGFloat = test == "wrong turn" ? 0.70 : 0.5
            let pulse = try prepare(&a, x: x)
            if test == "uncertain receipt" { a.didFail(pulse) } else { a.didSend(pulse) }
            let next: WizardFrame
            switch test {
            case "farther": next = scene(0.8, distance: 16)
            case "wrong turn": next = scene(0.8, x: 0.74)
            case "lost sight": next = scene(0.8, sight: false)
            default: next = scene(2.2, x: x)
            }
            XCTAssertNil(read(&a, next).pulse)
            for t in [2.5,2.8,3.1,3.4] { XCTAssertNil(read(&a, scene(t)).pulse) }
        }
    }
}
