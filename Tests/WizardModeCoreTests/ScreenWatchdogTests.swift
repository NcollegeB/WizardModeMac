import XCTest
@testable import WizardModeCore

final class ScreenWatchdogTests: XCTestCase {
    private func line(_ text: String, x: CGFloat = 0.5, y: CGFloat, confidence: Float = 0.9) -> WizardTextLine {
        WizardTextLine(text: text, confidence: confidence, bounds: CGRect(x: x - 0.1, y: y - 0.015, width: 0.2, height: 0.03))
    }

    func testEndorsePanelIsClosable() throws {
        let popup = try XCTUnwrap(PopupClassifier.classify([
            line("Endorse a wizard you played with!", y: 0.35), line("Test Spellwizard", y: 0.45),
            line("Endorse", x: 0.42, y: 0.6), line("Close", x: 0.58, y: 0.6)]))
        XCTAssertEqual(popup.kind, "endorse")
        XCTAssertEqual(popup.button, "Close")
        XCTAssertEqual(popup.text, "Endorse a wizard you played with! Test Spellwizard")
    }

    func testFriendRequestNeedsAButton() throws {
        let text = line("Lily Stormcaller wants to be your friend.", y: 0.4)
        XCTAssertNil(PopupClassifier.classify([text]))
        let popup = try XCTUnwrap(PopupClassifier.classify([text, line("Yes", x: 0.42, y: 0.55), line("No", x: 0.58, y: 0.55)]))
        XCTAssertEqual(popup.kind, "friend")
        XCTAssertEqual(popup.button, "No")
    }

    func testChatAndNpcDialogueAreNotPopups() {
        XCTAssertNil(PopupClassifier.classify([line("Lily: want to be friends? lol", x: 0.08, y: 0.8),
                                               line("Defeat Skeletal Pirate(s) in Unicorn Way (0 of 2)", y: 0.93)]))
        XCTAssertNil(PopupClassifier.classify([line("Will you help me, young wizard?", y: 0.84),
                                               line("Accept", x: 0.42, y: 0.88), line("Decline", x: 0.58, y: 0.88)]),
                     "quest offers stay with the dialogue loop")
    }

    func testDisconnectIsReportedNotClosed() throws {
        let popup = try XCTUnwrap(PopupClassifier.classify([line("You have been disconnected from the server.", y: 0.45),
                                                            line("OK", y: 0.55)]))
        XCTAssertEqual(popup.kind, "disconnected")
    }

    func testReportedWarningIsFlaggedWithoutAButton() throws {
        // Live, 2026-11-24: the wide warning text was missed by the modal rule.
        let popup = try XCTUnwrap(PopupClassifier.classify([
            line("YOU HAVE BEEN REPORTED!", y: 0.38),
            line("Remember, the use of foul or inappropriate language will not be tolerated,", x: 0.5, y: 0.45),
            line("and could result in account suspension.", y: 0.5),
            line("OK", y: 0.6)]))
        XCTAssertEqual(popup.kind, "reported")
        XCTAssertEqual(popup.button, "OK")
    }

    func testQuestBoxesAreLeftToTheQuestingLoop() {
        XCTAssertNil(PopupClassifier.classify([line("Choose your next quest", y: 0.35), line("Colossal Trouble", y: 0.45),
                                               line("Diego the Duelmaster", y: 0.5), line("OK", y: 0.62)]))
    }

    func testFriendRequestIsNotTakenForAQuestBox() throws {
        // "request" contains "quest"; the quest rule must match whole words only.
        let popup = try XCTUnwrap(PopupClassifier.classify([line("You have a new friend request from Lily Stormcaller.", y: 0.4),
                                                            line("Yes", x: 0.42, y: 0.55), line("No", x: 0.58, y: 0.55)]))
        XCTAssertEqual(popup.kind, "friend")
        XCTAssertEqual(popup.button, "No")
    }

    func testTeamUpQueueIsLeftToTeamUp() {
        XCTAssertNil(PopupClassifier.classify([line("Team Up", y: 0.35), line("Waiting for wizards: 2/4", y: 0.45),
                                               line("Cancel", y: 0.6)]))
    }

    func testTutorialPageIsSteppedWithNext() throws {
        // A lesson or tip with a Next button: reported as "tutorial" with Next as its button, and
        // SKIP TUTORIAL is not taken for its way out.
        let popup = try XCTUnwrap(PopupClassifier.classify([
            line("Your Spellbook holds your cards. Open it with the P key.", y: 0.42),
            line("NEXT", x: 0.6, y: 0.62), line("SKIP TUTORIAL", x: 0.4, y: 0.62)]))
        XCTAssertEqual(popup.kind, "tutorial")
        XCTAssertEqual(popup.button, "NEXT")
    }

    func testNextOnTheDialogueRowIsNotATutorial() {
        XCTAssertNil(PopupClassifier.classify([line("Will you help me, young wizard?", y: 0.84),
                                               line("Next", x: 0.7, y: 0.88)]))
    }

    func testUnknownCentredBoxIsOnlyAModal() throws {
        let popup = try XCTUnwrap(PopupClassifier.classify([line("Are you sure you want to leave?", y: 0.45),
                                                            line("Yes", x: 0.42, y: 0.55), line("No", x: 0.58, y: 0.55)]))
        XCTAssertEqual(popup.kind, "modal")
    }

    func testSamePopupKeepsItsID() throws {
        let a = try XCTUnwrap(PopupClassifier.classify([line("Endorse this wizard?", y: 0.4), line("Close", y: 0.6)]))
        let b = try XCTUnwrap(PopupClassifier.classify([line("Endorse this wizard?", y: 0.41), line("Close", y: 0.6, confidence: 0.7)]))
        XCTAssertEqual(a.id, b.id)
        XCTAssertEqual(PopupClassifier.fingerprint("x"), PopupClassifier.fingerprint("x"))
    }

    func testFreezeCountsOnlyAnUnchangedPicture() {
        var tracker = FreezeTracker()
        let still = [UInt8](repeating: 90, count: 16)
        var moving = still; moving[3] = 140
        let start = Date(timeIntervalSince1970: 1000)
        XCTAssertEqual(tracker.observe(still, at: start), 0)
        XCTAssertEqual(tracker.observe(still.map { $0 + 2 }, at: start + 3), 3, "compression noise is not movement")
        XCTAssertEqual(tracker.observe(still, at: start + 60), 60)
        XCTAssertEqual(tracker.observe(moving, at: start + 63), 0)
        XCTAssertEqual(tracker.observe(moving, at: start + 66), 3)
        tracker.reset()
        XCTAssertEqual(tracker.observe(moving, at: start + 90), 0)
    }

    func testReportRoundTripsForTheEngine() throws {
        let report = ScreenReport(updated: 1795400000.5, windowSeen: true, frozenSeconds: 12,
                                  popup: ScreenPopup(id: "abc", kind: "endorse", text: "Endorse", button: "Close"))
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(report)) as? [String: Any])
        XCTAssertEqual(object["frozenSeconds"] as? Double, 12)
        XCTAssertEqual((object["popup"] as? [String: Any])?["kind"] as? String, "endorse")
        XCTAssertTrue(report.summary.contains("endorse"))
    }

    func testDeadWindowNextToALiveOneIsAGhost() throws {
        let ghost = try XCTUnwrap(GhostWindow.pick([(id: 7, pid: 70, still: 95), (id: 8, pid: 80, still: 0)], engineHasClient: true))
        XCTAssertEqual(ghost, GhostWindow(windowID: 7, pid: 70, frozenSeconds: 95))
        XCTAssertNil(GhostWindow.pick([(id: 7, pid: 70, still: 30), (id: 8, pid: 80, still: 0)], engineHasClient: true),
                     "not still for long enough")
    }

    func testLoneStillWindowIsAGhostOnlyWhenTheEngineSeesNoClient() {
        XCTAssertNil(GhostWindow.pick([(id: 7, pid: 70, still: 120)], engineHasClient: true),
                     "a live client that stopped drawing is a freeze, left to the engine")
        XCTAssertEqual(GhostWindow.pick([(id: 7, pid: 70, still: 120)], engineHasClient: false)?.pid, 70)
        XCTAssertNil(GhostWindow.pick([(id: 7, pid: 70, still: 120), (id: 8, pid: 80, still: 120)], engineHasClient: false),
                     "two still windows: nothing says which one is dead")
    }

    func testLoginBoxIsLeftToAutomaticLogin() {
        // As read from the live client after a restart.
        XCTAssertNil(PopupClassifier.classify([line("C*LOGIN", y: 0.4), line("ACCOUNT:", x: 0.4, y: 0.46), line("PASSWORD:", x: 0.4, y: 0.52),
                                               line("OK", x: 0.42, y: 0.6), line("CANCEL", x: 0.58, y: 0.6)]))
    }

    func testSpellTrainerConfirmationIsOnlyReported() throws {
        // Live, 2026-11-24: a crowns price on the trainer made this look like an upsell.
        let popup = try XCTUnwrap(PopupClassifier.classify([line("DREAM SHIELD", y: 0.38), line("Cost: Free (or 25 Crowns)", y: 0.42),
                                                            line("Are you sure you want to add this spell to your spellbook?", y: 0.47),
                                                            line("YES", x: 0.42, y: 0.56), line("NO", x: 0.58, y: 0.56)]))
        XCTAssertEqual(popup.kind, "modal")
    }

    func testZoneNotFoundAsksForReconnect() throws {
        let popup = try XCTUnwrap(PopupClassifier.classify([line("PROBLEM", y: 0.4),
                                                            line("Unable to find your zone on server (connect too long?)", y: 0.46),
                                                            line("RECONNECT", x: 0.42, y: 0.56), line("QUIT", x: 0.58, y: 0.56)]))
        XCTAssertEqual(popup.kind, "reconnect")
        XCTAssertEqual(popup.button, "RECONNECT")
    }
}
