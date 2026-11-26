import XCTest
import CoreGraphics
@testable import WizardModeCore

@MainActor
private final class CombatKeyDriver {
    var now = Date(timeIntervalSince1970: 1000)
    var keys: [OfficialKeyAction] = []
    var evidence: [OfficialKeyEvidence] = []
    var delay = false
    var continuation: CheckedContinuation<OfficialKeyReceipt, Error>?
    var stops = 0
    var keyDuration: TimeInterval = 0
    var entered: CheckedContinuation<Void, Never>?
    lazy var engine = CombatKeyboard(performKey: { [unowned self] key, _, evidence in
        keys.append(key); self.evidence.append(evidence)
        entered?.resume(); entered = nil
        if delay { return try await withCheckedThrowingContinuation { continuation = $0 } }
        now = now.addingTimeInterval(keyDuration)
        return receipt(key)
    }, stopKeys: { [unowned self] in
        stops += 1
        if let continuation { self.continuation = nil; continuation.resume(returning: receipt(keys.last!, cancelled: true)) }
    }, clock: { [unowned self] in now })
    func receipt(_ key: OfficialKeyAction, cancelled: Bool = false) -> OfficialKeyReceipt {
        .init(action: key, keyDownQueued: true, keyUpQueued: true, cancelled: cancelled,
              targetChanged: false, heldMilliseconds: 20, gameEffectConfirmed: false,
              pointerUnchanged: true, foregroundUnchanged: true,
              modifierDownQueued: key.usesModifier, modifierUpQueued: key.usesModifier)
    }
    func waitForKey() async {
        if !keys.isEmpty { return }
        await withCheckedContinuation { entered = $0 }
    }
}

@MainActor
final class CombatKeyboardTests: XCTestCase {
    private let base = Date(timeIntervalSince1970: 1000)
    private func line(_ value: String, x: CGFloat, y: CGFloat, width: CGFloat = 0.12,
                      height: CGFloat = 0.02) -> WizardTextLine {
        .init(text: value, confidence: 0.99, bounds: CGRect(x: x, y: y, width: width, height: height))
    }
    private func focus(_ name: String = "Dark Sprite", count: Int = 1, playable: Bool = true,
                       x: CGFloat = 0.40) -> WizardCardFocus {
        .init(name: name, candidateBounds: (0..<count).map {
            CGRect(x: x + CGFloat($0) * 0.08, y: 0.32, width: 0.14, height: 0.25)
        }, isPlayable: playable)
    }
    private func frame(_ t: Double, focus: WizardCardFocus? = nil,
                       names: [String] = ["Dark Sprite", "Thunder Snake"], playable: Bool = true,
                       extra: [WizardTextLine] = [], enemy: String = "Lost Soul", width: CGFloat = 1000,
                       id: CGWindowID = 42, pass: Bool = true) -> WizardFrame {
        let window = WizardWindow(id: id, pid: 17, bundleID: "verified.test", title: "Wizard101",
            frame: CGRect(x: 100, y: 200, width: width, height: 800), isOnScreen: true)
        var lines = [line(enemy, x: 0.10, y: 0.03), line("55/55", x: 0.10, y: 0.052, height: 0.015)] + extra
        if pass { lines.append(line("PASS", x: 0.30, y: 0.62)) }
        let cards = names.enumerated().map { index, name in
            WizardCardObservation(name: name,
                bounds: CGRect(x: 0.30 + CGFloat(index) * 0.10, y: 0.40, width: 0.08, height: 0.20),
                isPlayable: playable)
        }
        return .init(window: window, capturedAt: base.addingTimeInterval(t), pixelWidth: 1000, pixelHeight: 800,
                     lines: lines, cards: cards, focusedCard: focus)
    }
    private func state(round: Int = 1, selection: String? = nil, casts: Int = 0,
                       planning: Bool = true, zone: String = "WizardCity/WC_Streets/WC_Unicorn") -> GameLogState {
        var result = GameLogState(); result.zone = zone; result.duel = "local"
        result.roundGeneration = round; result.planning = planning
        result.selection = selection; result.acceptedCasts = casts; return result
    }
    private func advance(_ driver: CombatKeyDriver, _ t: Double, frame: WizardFrame? = nil,
                         state: GameLogState? = nil, fresh: WizardFrame? = nil,
                         freshState: GameLogState? = nil) async throws -> CombatKeyboardUpdate {
        driver.now = base.addingTimeInterval(t)
        let image = frame ?? self.frame(t, focus: focus())
        let log = state ?? self.state()
        return try await driver.engine.advance(frame: image, logState: log, configuration: .init(), refresh: {
            .init(frame: fresh ?? image, logState: freshState ?? log)
        }, now: driver.now)
    }

    private func prime(_ d: CombatKeyDriver, names: [String] = ["Dark Sprite", "Thunder Snake"],
                       count: Int = 1) async throws {
        let first = try await advance(d, 0, frame: frame(0, names: names))
        XCTAssertEqual(first.sentKey, .focusNext)
        let second = try await advance(d, 0.3, frame: frame(0.3, focus: focus(count: count), names: names))
        XCTAssertNil(second.sentKey)
        let third = try await advance(d, 0.6, frame: frame(0.6, focus: focus(count: count), names: names))
        XCTAssertEqual(third.sentKey, .selectFocused)
    }
    func testUnknownFocusNavigatesOnceAndNeverBlindSelects() async throws {
        let d = CombatKeyDriver()
        let first = try await advance(d, 0, frame: frame(0))
        XCTAssertEqual(first.sentKey, .focusNext); XCTAssertFalse(first.acceptedCast)
        _ = try await advance(d, 0.3, frame: frame(0.3))
        _ = try await advance(d, 1.0, frame: frame(1.0))
        let held = try await advance(d, 5.1, frame: frame(5.1))
        XCTAssertEqual(d.keys, [.focusNext]); XCTAssertFalse(held.waitingForObservation)
    }
    func testPreexistingHoverCannotAuthorizeSpaceWithoutNavigationResponse() async throws {
        let d = CombatKeyDriver()
        let first = try await advance(d, 0)
        XCTAssertEqual(first.sentKey, .focusNext)
        for t in [0.3, 0.6, 0.9, 1.2, 5.1] { _ = try await advance(d, t) }
        XCTAssertEqual(d.keys, [.focusNext])
    }
    func testTwoFreshTypedFocusFramesAfterNavigationThenOneSelect() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
        XCTAssertEqual(d.evidence.last?.label, "Dark Sprite")
        let waiting = try await advance(d, 0.9)
        XCTAssertFalse(waiting.acceptedCast); XCTAssertEqual(d.keys.count, 2)
    }
    func testNavigationResponseMustChangeExistingFocusedIdentityOrGeometry() async throws {
        let d = CombatKeyDriver()
        _ = try await advance(d, 0)
        _ = try await advance(d, 0.3, frame: frame(0.3, focus: focus("Thunder Snake")))
        let changed = try await advance(d, 0.6, frame: frame(0.6, focus: focus("Thunder Snake")))
        XCTAssertEqual(changed.sentKey, .selectFocused)
        XCTAssertEqual(d.evidence.last?.label, "Thunder Snake")
    }
    func testSameSpellDuplicateFocusCanSelectButUnplayableCannot() async throws {
        let d = CombatKeyDriver()
        try await prime(d, names: ["Dark Sprite", "Dark Sprite", "Thunder Snake"], count: 2)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
        let rejected = CombatKeyDriver()
        _ = try await advance(rejected, 0, frame: frame(0, focus: focus(playable: false), playable: false))
        _ = try await advance(rejected, 0.3, frame: frame(0.3, focus: focus(playable: false), playable: false))
        XCTAssertTrue(rejected.keys.isEmpty)
    }
    func testDuplicateFrameAndDifferentFocusDoNotFormStablePair() async throws {
        let d = CombatKeyDriver()
        _ = try await advance(d, 0, frame: frame(0))
        for _ in 0..<3 { _ = try await advance(d, 0.3) }
        _ = try await advance(d, 0.6, frame: frame(0.6, focus: focus("Thunder Snake")))
        XCTAssertEqual(d.keys, [.focusNext])
        let confirmed = try await advance(d, 0.9, frame: frame(0.9, focus: focus("Thunder Snake")))
        XCTAssertEqual(confirmed.sentKey, .selectFocused)
    }
    func testOnlyLocalCastMoveCountsAsAcceptanceAndOnlyOnce() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        let insufficient = try await advance(d, 0.9, state: state(casts: 1))
        XCTAssertFalse(insufficient.acceptedCast)
        let accepted = try await advance(d, 1.2, state: state(selection: "Cast Spell", casts: 1))
        XCTAssertTrue(accepted.acceptedCast)
        let repeated = try await advance(d, 1.5, state: state(selection: "Cast Spell", casts: 1))
        XCTAssertFalse(repeated.acceptedCast)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
    }
    func testOrdinaryEnemyPlateAndTargetPromptDoNotAuthorizeSecondSpace() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        let target = frame(0.9, names: [], extra: [line("Select a target", x: 0.4, y: 0.6)], pass: false)
        let waiting = try await advance(d, 0.9, frame: target)
        XCTAssertTrue(waiting.waitingForObservation); XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
        let timeout = try await advance(d, 5.7, frame: frame(5.7, names: [], pass: false))
        XCTAssertFalse(timeout.waitingForObservation); XCTAssertEqual(d.keys.count, 2)
    }
    func testManualMoveNeverReplacedEvenAfterUnready() async throws {
        let d = CombatKeyDriver()
        _ = try await advance(d, 0, state: state(selection: "Pass"))
        _ = try await advance(d, 0.3); _ = try await advance(d, 0.6)
        XCTAssertTrue(d.keys.isEmpty)
    }
    func testFinalRefreshRejectsChangedTurnFocusWindowOrAge() async throws {
        for mode in 0..<4 {
            let d = CombatKeyDriver()
            _ = try await advance(d, 0, frame: frame(0)); _ = try await advance(d, 0.3)
            var refreshed = frame(0.6, focus: focus()); var refreshedState = state()
            if mode == 0 { refreshedState = state(round: 2) }
            if mode == 1 { refreshed = frame(0.6, focus: focus("Thunder Snake")) }
            if mode == 2 { refreshed = frame(0.6, focus: focus(), width: 1200) }
            if mode == 3 { refreshed = frame(-2, focus: focus()) }
            _ = try await advance(d, 0.6, fresh: refreshed, freshState: refreshedState)
            XCTAssertEqual(d.keys, [.focusNext])
        }
    }
    func testResizeCannotResetAlreadyAttemptedSameTurn() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        _ = try await advance(d, 0.9, frame: frame(0.9, focus: focus(), width: 1200))
        _ = try await advance(d, 1.2, frame: frame(1.2, focus: focus(), width: 1200))
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
    }
    func testStopRetainsTurnReservationAndNewTurnRequiresNewFocusResponse() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        try await d.engine.stop()
        _ = try await advance(d, 0.9); _ = try await advance(d, 1.2)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused]); XCTAssertEqual(d.stops, 1)
        let newTurn = try await advance(d, 1.5, state: state(round: 2))
        XCTAssertEqual(newTurn.sentKey, .focusNext)
        _ = try await advance(d, 1.8, state: state(round: 2))
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused, .focusNext])
    }
    func testStopWhileKeyInFlightAwaitsFakeRelease() async throws {
        let d = CombatKeyDriver(); d.delay = true
        let job = Task { try await self.advance(d, 0, frame: self.frame(0)) }
        await d.waitForKey()
        try await d.engine.stop()
        _ = try await job.value
        XCTAssertNil(d.continuation); XCTAssertEqual(d.stops, 1)
        _ = try await advance(d, 0.6)
        XCTAssertEqual(d.keys.count, 1)
    }
    func testMenuWrongEnemyAndMissingLogPlanningNeverInput() async throws {
        for mode in 0..<3 {
            let d = CombatKeyDriver()
            for t in [0.0, 0.3] {
                let image = mode == 0 ? frame(t, focus: focus(), extra: [line("Backpack", x: 0.4, y: 0.3)])
                    : mode == 1 ? frame(t, focus: focus(), enemy: "Skeletal Pirate") : frame(t, focus: focus())
                _ = try await advance(d, t, frame: image, state: state(planning: mode != 2))
            }
            XCTAssertTrue(d.keys.isEmpty)
        }
    }
    func testObservationDeadlineStartsAfterKeyReleaseReceipt() async throws {
        let d = CombatKeyDriver(); d.keyDuration = 1
        _ = try await advance(d, 0, frame: frame(0))
        let within = try await advance(d, 5.5, frame: frame(5.5))
        XCTAssertTrue(within.waitingForObservation)
        let expired = try await advance(d, 6.1, frame: frame(6.1))
        XCTAssertFalse(expired.waitingForObservation); XCTAssertEqual(d.keys, [.focusNext])
    }
    func testFinalFocusMismatchRequiresFreshOwnedNavigationProof() async throws {
        let d = CombatKeyDriver()
        _ = try await advance(d, 0, frame: frame(0)); _ = try await advance(d, 0.3)
        _ = try await advance(d, 0.6, fresh: frame(0.6, focus: focus(x: 0.6)))
        XCTAssertEqual(d.keys, [.focusNext])
        let navigation = try await advance(d, 0.9)
        XCTAssertEqual(navigation.sentKey, .focusNext)
        _ = try await advance(d, 1.2, frame: frame(1.2, focus: focus("Thunder Snake")))
        let select = try await advance(d, 1.5, frame: frame(1.5, focus: focus("Thunder Snake")))
        XCTAssertEqual(select.sentKey, .selectFocused)
    }
    func testRegressingRoundDoesNotEraseTurnReservation() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        _ = try await advance(d, 0.9, state: state(round: 2))
        let stale = try await advance(d, 1.2, state: state(round: 1))
        XCTAssertFalse(stale.waitingForObservation)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused, .focusNext])
    }

    func testRecreatedWindowInSameGameProcessCannotResetAttemptedTurn() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        let changed = try await advance(d, 0.9, frame: frame(0.9, focus: focus(), id: 99))
        XCTAssertFalse(changed.waitingForObservation)
        _ = try await advance(d, 1.2, frame: frame(1.2, focus: focus(), id: 99))
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
    }

    private func targetFrame(_ t: Double, mode: String = "players", enemy: String = "Lost Soul") -> WizardFrame {
        frame(t, names: [], extra: [line("highlighted \(mode) to select target", x: 0.3, y: 0.6, width: 0.4)],
              enemy: enemy, pass: false)
    }
    func testOwnedCardSelectAndTwoPlayerTargetFramesAllowOneNoncommittingUp() async throws {
        let d = CombatKeyDriver(); try await prime(d)
        let first = try await advance(d, 0.9, frame: targetFrame(0.9))
        XCTAssertNil(first.sentKey)
        let second = try await advance(d, 1.2, frame: targetFrame(1.2))
        XCTAssertEqual(second.sentKey, .focusAbove)
        for t in [1.5, 1.8, 2.1] { _ = try await advance(d, t, frame: targetFrame(t)) }
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused, .focusAbove])
        let accepted = try await advance(d, 2.4, frame: targetFrame(2.4),
                                         state: state(selection: "Cast Spell", casts: 1))
        XCTAssertTrue(accepted.acceptedCast)
    }
    func testTeamOrUnknownTargetAndWrongEnemyNeverNavigateOrSelect() async throws {
        for mode in ["team", "unknown"] {
            let d = CombatKeyDriver(); try await prime(d)
            for t in [0.9, 1.2] { _ = try await advance(d, t, frame: targetFrame(t, mode: mode)) }
            XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
        }
        let d = CombatKeyDriver(); try await prime(d)
        for t in [0.9, 1.2] { _ = try await advance(d, t, frame: targetFrame(t, enemy: "Skeletal Pirate")) }
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused])
    }
    func testPlayerTargetPhaseWithoutOwnedCardSelectDoesNotNavigate() async throws {
        let d = CombatKeyDriver()
        for t in [0.0, 0.3, 0.6] { _ = try await advance(d, t, frame: targetFrame(t)) }
        XCTAssertTrue(d.keys.isEmpty)
    }
    func testTargetPhaseMustSurviveFinalRefreshAndStopsWithoutFocusedEnemy() async throws {
        let changed = CombatKeyDriver(); try await prime(changed)
        _ = try await advance(changed, 0.9, frame: targetFrame(0.9))
        let rejected = try await advance(changed, 1.2, frame: targetFrame(1.2), fresh: targetFrame(1.2, mode: "team"))
        XCTAssertFalse(rejected.waitingForObservation)
        XCTAssertEqual(changed.keys, [.focusNext, .selectFocused])
        let d = CombatKeyDriver(); try await prime(d)
        _ = try await advance(d, 0.9, frame: targetFrame(0.9)); _ = try await advance(d, 1.2, frame: targetFrame(1.2))
        let expired = try await advance(d, 6.3, frame: targetFrame(6.3))
        XCTAssertFalse(expired.waitingForObservation)
        XCTAssertEqual(d.keys, [.focusNext, .selectFocused, .focusAbove])
    }

}
