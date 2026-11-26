import XCTest
@testable import WizardModeCore

final class ScreenPermissionTests: XCTestCase {
    func testAllowedIsFine() {
        XCTAssertNil(ScreenPermission.problem(allowed: true, grantedBuild: "a", currentBuild: "b"))
    }

    func testRefusedAfterARebuildIsAStaleGrant() {
        XCTAssertEqual(ScreenPermission.problem(allowed: false, grantedBuild: "old", currentBuild: "new"), .staleAfterRebuild)
    }

    func testRefusedOnTheSameBuildOrNeverGranted() {
        XCTAssertEqual(ScreenPermission.problem(allowed: false, grantedBuild: "same", currentBuild: "same"), .missing)
        XCTAssertEqual(ScreenPermission.problem(allowed: false, grantedBuild: nil, currentBuild: "new"), .missing)
    }

    func testAdviceSaysWhatToPress() {
        for problem in [ScreenPermission.Problem.staleAfterRebuild, .missing] {
            let text = ScreenPermission.advice(problem)
            XCTAssertTrue(text.contains("Quit and reopen"))
            XCTAssertTrue(text.contains("Reset permission"))
        }
    }

    func testBuildStampOfAFile() throws {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try Data("x".utf8).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        XCTAssertTrue(ScreenPermission.currentBuild(executable: file).hasSuffix("-1"))
        XCTAssertEqual(ScreenPermission.currentBuild(executable: nil), "unknown")
    }
}
