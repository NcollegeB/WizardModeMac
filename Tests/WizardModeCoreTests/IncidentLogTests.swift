import XCTest
@testable import WizardModeCore

final class IncidentLogTests: XCTestCase {
    func temporaryDirectory() throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("incident-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testRecordsAndReadsBack() throws {
        let run = try temporaryDirectory()
        IncidentLog.record(Incident(time: 1, component: "engine", summary: "stopped"), runDirectory: run)
        IncidentLog.record(Incident(time: 2, component: "game", summary: "lost"), runDirectory: run)
        XCTAssertEqual(IncidentLog.recent(runDirectory: run).map(\.component), ["engine", "game"])
    }

    func testReadsAMacCrashReport() throws {
        let header = #"{"app_name":"WizardModeMac","timestamp":"2026-11-25 16:58:51.00 -0800","name":"WizardModeMac"}"#
        let body = #"{"exception":{"type":"EXC_BREAKPOINT","signal":"SIGTRAP"},"faultingThread":0,"threads":[{"frames":[{"symbol":"Swift runtime failure: Double value cannot be converted to Int"},{"symbol":"ActivityText.point"}]}]}"#
        let incident = try XCTUnwrap(IncidentLog.crash(fromReport: header + "\n" + body))
        XCTAssertEqual(incident.component, "app")
        XCTAssertTrue(incident.summary.contains("EXC_BREAKPOINT"))
        XCTAssertEqual(incident.lines.first, "Swift runtime failure: Double value cannot be converted to Int")
    }

    func testFindsOnlyNewReportsOfWatchedProcesses() throws {
        let dir = try temporaryDirectory()
        let before = Date().addingTimeInterval(-60)
        try "x".write(to: dir.appendingPathComponent("WizardModeMac-1.ips"), atomically: true, encoding: .utf8)
        try "x".write(to: dir.appendingPathComponent("Safari-1.ips"), atomically: true, encoding: .utf8)
        try "x".write(to: dir.appendingPathComponent("wine-preloader-1.ips"), atomically: true, encoding: .utf8)
        let found = IncidentLog.newCrashReports(in: dir, since: before).map(\.lastPathComponent)
        XCTAssertEqual(Set(found), ["WizardModeMac-1.ips", "wine-preloader-1.ips"])
        XCTAssertTrue(IncidentLog.newCrashReports(in: dir, since: Date().addingTimeInterval(60)).isEmpty)
    }
}
