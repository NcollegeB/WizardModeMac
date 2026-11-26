import XCTest
@testable import WizardModeCore

final class BuildInfoTests: XCTestCase {
    func testTheStampFromInfoPlist() {
        let info: [String: Any] = ["WMBuildCommit": "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d", "WMBuildDate": "2026-11-26T09:49:12Z", "WMBuildDirty": false]
        let build = BuildInfo(infoDictionary: info)
        XCTAssertEqual(build.short, "1a2b3c4")
        XCTAssertEqual(build.label(timeZone: TimeZone(identifier: "UTC")!), "Build 1a2b3c4 · 26 Nov 2026")
        XCTAssertEqual(BuildInfo(commit: "1a2b3c4d5e6f", dirty: true).label(), "Build 1a2b3c4 · with local changes")
        XCTAssertEqual(BuildInfo(infoDictionary: nil).label(), "Development build", "swift run has no stamp")
        XCTAssertNil(BuildInfo(infoDictionary: ["WMBuildCommit": ""]).commit)
    }

    func testTheWindowSaysWhenTheEngineIsAnotherBuild() {
        let app = BuildInfo(commit: "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d")
        XCTAssertNil(app.mismatch(engineBuild: "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d"))
        XCTAssertNil(app.mismatch(engineBuild: "1A2B3C4"), "a short id of the same commit")
        XCTAssertNil(app.mismatch(engineBuild: nil), "an engine from before build stamps says nothing")
        XCTAssertNil(BuildInfo(commit: nil).mismatch(engineBuild: "ffffffff"), "a development build compares with nothing")
        XCTAssertEqual(app.mismatch(engineBuild: "9f8e7d6c5b4a"), "The running engine is build 9f8e7d6, not this app's 1a2b3c4.")
    }

    func testTheEngineBuildDecodesFromStatus() throws {
        let status = try JSONDecoder().decode(EngineStatus.self, from: Data(#"{"phase": "running", "updated": 1, "build": "9f8e7d6c5b4a", "runId": "r1", "hostPid": 4242, "loopLag": 0.4, "leftovers": 0, "stopCode": null}"#.utf8))
        XCTAssertEqual(status.build, "9f8e7d6c5b4a")
        XCTAssertEqual(status.runId, "r1")
        XCTAssertEqual(status.hostPid, 4242)
        XCTAssertEqual(status.loopLag, 0.4)
    }

    func testZoneNamesOfEveryWorld() {
        XCTAssertEqual(ZoneName.words("WC_OldeTown"), "Olde Town")
        XCTAssertEqual(ZoneName.words("KT_Hub"), "Hub")
        XCTAssertEqual(ZoneName.words("MB_Hub"), "Hub")
        XCTAssertEqual(ZoneName.words("WizardCity"), "Wizard City")
        XCTAssertEqual(ZoneName.words("Interiors"), "Interiors")
        XCTAssertEqual(ZoneName.words("WC_Unicorn_HedgeMaze"), "Unicorn Hedge Maze")
        XCTAssertEqual(ZoneName.words("Some_Place"), "Some Place", "not a world code: lower case after the first letter")
        XCTAssertEqual(ZoneName.words("WC_"), "WC ", "nothing after the code: keep it")
        let status = EngineStatus(phase: "running", updated: 1, zone: "Krokotopia/KT_Hub")
        XCTAssertEqual(status.displayZone, "Krokotopia · Hub")
    }
}
