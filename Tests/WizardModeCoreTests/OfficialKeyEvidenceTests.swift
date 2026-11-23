import XCTest
@testable import WizardModeCore

private actor EvidenceKeys: OfficialKeyTransport {
    enum Mode { case normal, missingModifierRelease, primaryRefused, unexpectedModifier }
    var mode: Mode = .normal
    var pulses = 0
    var inspections = 0
    func setMode(_ mode: Mode) { self.mode = mode }
    func inspect() async throws -> [RuntimeKeyWindow] {
        inspections += 1
        return [.init(hwnd: 123, pid: 77, title: "Wizard101", client: [0, 0, 1920, 1243], outer: [0, 0, 1920, 1243])]
    }
    func pulse(_ action: OfficialKeyAction, target: RuntimeKeyWindow, cancellation: KeyCancellation) async throws -> OfficialKeyReceipt {
        pulses += 1
        return .init(action: action, keyDownQueued: mode != .primaryRefused, keyUpQueued: mode != .primaryRefused,
                     cancelled: false, targetChanged: false, heldMilliseconds: action.maximumPulseMilliseconds,
                     gameEffectConfirmed: false, pointerUnchanged: true, foregroundUnchanged: true,
                     modifierDownQueued: action.usesModifier || mode == .unexpectedModifier,
                     modifierUpQueued: (action.usesModifier && mode != .missingModifierRelease) || mode == .unexpectedModifier,
                     primaryDownFailed: mode == .primaryRefused)
    }
}

final class OfficialKeyEvidenceTests: XCTestCase {
    private let window = WizardWindow(id: 42, pid: 17, bundleID: "verified.test", title: "Wizard101",
                                      frame: CGRect(x: 0, y: 0, width: 1920, height: 1243), isOnScreen: true)
    private func evidence(_ context: OfficialKeyEvidence.Context, _ label: String = "Dark Sprite", age: TimeInterval = 0,
                          target: WizardWindow? = nil) -> OfficialKeyEvidence {
        let frame = WizardFrame(window: target ?? window, capturedAt: Date().addingTimeInterval(-age),
                                pixelWidth: 1920, pixelHeight: 1243, lines: [])
        return .init(frame: frame, context: context, label: label)
    }

    func testFocusActionsRequireEvidenceBeforeInspection() async {
        for action in [OfficialKeyAction.focusNext, .focusPrevious, .focusAbove, .selectFocused] {
            let fake = EvidenceKeys(); let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
            do { _ = try await input.perform(action, in: window); XCTFail("Missing proof accepted") }
            catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
            let count = await fake.inspections; XCTAssertEqual(count, 0)
        }
    }

    func testFreshPlanningEvidenceAllowsOnlyFixedNavigation() async throws {
        let fake = EvidenceKeys(); let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        for action in [OfficialKeyAction.focusNext, .focusPrevious, .focusAbove] {
            let receipt = try await input.perform(action, in: window, evidence: evidence(.combatPlanning, "Planning"))
            XCTAssertTrue(receipt.modifierDownQueued); XCTAssertTrue(receipt.modifierUpQueued)
            XCTAssertFalse(receipt.gameEffectConfirmed)
        }
        do { _ = try await input.perform(.selectFocused, in: window, evidence: evidence(.combatPlanning, "Planning")); XCTFail("Planning alone selected") }
        catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
        let count = await fake.pulses; XCTAssertEqual(count, 3)
    }

    func testOnlyNamedFocusedTargetsAuthorizeCombatSpace() async throws {
        let fake = EvidenceKeys(); let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        for context in [OfficialKeyEvidence.Context.focusedSpell, .focusedEnemy] {
            let receipt = try await input.perform(.selectFocused, in: window, evidence: evidence(context))
            XCTAssertTrue(receipt.keyUpQueued); XCTAssertFalse(receipt.modifierDownQueued)
            do { _ = try await input.perform(.selectFocused, in: window, evidence: evidence(context, " \n ")); XCTFail("Empty focus proof accepted") }
            catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
        }
        let count = await fake.pulses; XCTAssertEqual(count, 2)
    }

    func testExpiredFutureAndOtherWindowEvidenceCannotAuthorize() async {
        let other = WizardWindow(id: 43, pid: window.pid, bundleID: window.bundleID, title: window.title,
                                 frame: window.frame, isOnScreen: true)
        for proof in [evidence(.focusedSpell, age: 3), evidence(.focusedSpell, age: -3), evidence(.focusedSpell, target: other)] {
            let fake = EvidenceKeys(); let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
            do { _ = try await input.perform(.selectFocused, in: window, evidence: proof); XCTFail("Invalid proof accepted") }
            catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
            let count = await fake.pulses; XCTAssertEqual(count, 0)
        }
        let proof = evidence(.focusedSpell)
        XCTAssertFalse(proof.permits(.selectFocused, window: window, now: proof.capturedAt.addingTimeInterval(2.01)))
    }

    func testDialogueOnlyExactAdvanceLabelsAuthorizeSpace() async throws {
        let fake = EvidenceKeys(); let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        for label in ["More", " next ", "CONTINUE"] {
            _ = try await input.perform(.selectFocused, in: window, evidence: evidence(.dialogueAdvance, label))
        }
        for label in ["Accept", "Decline", "Buy", "Go", "More options", "", "Continue to shop"] {
            do { _ = try await input.perform(.selectFocused, in: window, evidence: evidence(.dialogueAdvance, label)); XCTFail("Non-advance dialogue accepted") }
            catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
        }
        do { _ = try await input.perform(.focusNext, in: window, evidence: evidence(.dialogueAdvance, "More")); XCTFail("Dialogue authorized Ctrl navigation") }
        catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
        let count = await fake.pulses; XCTAssertEqual(count, 3)
    }

    func testMissingCtrlReleaseLatchesSubsequentActions() async {
        let fake = EvidenceKeys(); await fake.setMode(.missingModifierRelease)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        do { _ = try await input.perform(.focusNext, in: window, evidence: evidence(.combatPlanning)); XCTFail("Missing Ctrl up accepted") }
        catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong release failure") } }
        await fake.setMode(.normal)
        do { _ = try await input.perform(.diagnosticBackpack, in: window); XCTFail("Release latch bypassed") }
        catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong latch failure") } }
        let count = await fake.pulses; XCTAssertEqual(count, 1)
    }

    func testFailedArrowWithCtrlReleasedRefusesWithoutFalseReleaseLatch() async throws {
        let fake = EvidenceKeys(); await fake.setMode(.primaryRefused)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        do { _ = try await input.perform(.focusNext, in: window, evidence: evidence(.combatPlanning)); XCTFail("Refused arrow accepted") }
        catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong refusal") } }
        let receipt = await input.lastReceipt
        XCTAssertEqual(receipt?.modifierDownQueued, true); XCTAssertEqual(receipt?.modifierUpQueued, true)
        await fake.setMode(.normal)
        _ = try await input.perform(.diagnosticBackpack, in: window)
        let count = await fake.pulses; XCTAssertEqual(count, 2)
    }

    func testUnexpectedModifierCannotBeAcceptedForPlainKey() async {
        let fake = EvidenceKeys(); await fake.setMode(.unexpectedModifier)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        do { _ = try await input.perform(.diagnosticBackpack, in: window); XCTFail("Unrequested modifier accepted") }
        catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong failure") } }
    }
}
