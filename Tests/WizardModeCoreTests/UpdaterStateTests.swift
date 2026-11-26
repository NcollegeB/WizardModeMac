import XCTest
@testable import WizardModeCore

final class UpdaterStateTests: XCTestCase {
    private func temporaryDirectory() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("updater tests " + UUID().uuidString)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: url) }
        return url
    }

    func testTheStateTheUpdaterWrites() throws {
        let folder = try temporaryDirectory()
        XCTAssertNil(UpdaterState.load(from: folder), "no updater set up")
        // As Tools/AutoUpdate/update.sh writes it (write_state).
        let text = #"{"updated": 1795400000.5, "state": "ready", "message": "Update 1a2b3c4 is ready. It installs when the app is closed, or press Install and reopen.", "app": "/Users/someone/Applications/WizardModeMac.app", "available": "1a2b3c4d", "installed": "9f8e7d6c", "ready": "1a2b3c4d", "previous": null, "hasPrevious": true}"#
        try Data(text.utf8).write(to: folder.appendingPathComponent("state.json"))
        let state = try XCTUnwrap(UpdaterState.load(from: folder))
        XCTAssertTrue(state.canInstall)
        XCTAssertTrue(state.canGoBack)
        XCTAssertFalse(state.isProblem)
        XCTAssertEqual(state.footerLine, "Update 1a2b3c4 is ready. It installs when the app is closed, or press Install and reopen.")
        XCTAssertTrue(state.manages(appAt: "/Users/someone/Applications/WizardModeMac.app/"))
        XCTAssertFalse(state.manages(appAt: "/Users/someone/code/WizardModeMac/.build/WizardModeMac.app"),
                       "a development build is not the updater's")
    }

    func testRefusedAndQuietStates() {
        let refused = UpdaterState(updated: 1, state: "testsFailed", message: "Update 1a2b3c4 was not installed: its tests failed. See test.log.")
        XCTAssertTrue(refused.isProblem)
        XCTAssertFalse(refused.canInstall)
        XCTAssertNotNil(refused.footerLine)
        XCTAssertNil(UpdaterState(updated: 1, state: "upToDate", message: "This is the latest version.").footerLine)
        XCTAssertNil(UpdaterState(updated: 1, state: "installed", message: "Installed 1a2b3c4.").footerLine)
        XCTAssertFalse(UpdaterState(updated: 1, state: "ready", message: "x").canInstall, "nothing named as ready")
    }
}
