import XCTest
@testable import WizardModeCore

final class EngineLivenessTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_800_000_000)

    private func status(_ phase: String = "running", run: String? = "a", age: TimeInterval = 1, at now: Date? = nil,
                        hostPid: Int32? = nil, loopLag: Double? = nil, stopCode: String? = nil, stopReason: String? = nil) -> EngineStatus {
        var text: [String: Any] = ["phase": phase, "updated": (now ?? t0).timeIntervalSince1970 - age]
        if let run { text["runId"] = run }
        if let hostPid { text["hostPid"] = hostPid }
        if let loopLag { text["loopLag"] = loopLag }
        if let stopCode { text["stopCode"] = stopCode }
        if let stopReason { text["stopReason"] = stopReason }
        let data = try! JSONSerialization.data(withJSONObject: text)
        return try! JSONDecoder().decode(EngineStatus.self, from: data)
    }

    private let noProcess: (Int32) -> Bool = { _ in false }
    private let anyProcess: (Int32) -> Bool = { _ in true }

    func testStartingThenRunning() {
        var live = EngineLiveness()
        live.started(runId: "a")
        XCTAssertEqual(live.observe(status: nil, ownProcess: ("a", true), now: t0, processExists: noProcess), .starting)
        XCTAssertEqual(live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess), .running)
        XCTAssertTrue(live.state.isActive)
    }

    func testABusyEngineIsNeverCalledStopped() {
        // The old rule: a status file older than 6 s was a stopped engine (false notices, double engines).
        var live = EngineLiveness()
        live.started(runId: "a")
        live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        for later in [20.0, 60, 600] {
            let now = t0.addingTimeInterval(later)
            XCTAssertEqual(live.observe(status: status(age: later, at: now), ownProcess: ("a", true), now: now, processExists: noProcess),
                           .busy(seconds: Int(later)))
        }
    }

    func testALateEventLoopIsBusy() {
        var live = EngineLiveness()
        live.started(runId: "a")
        XCTAssertEqual(live.observe(status: status(loopLag: 14.6), ownProcess: ("a", true), now: t0, processExists: noProcess), .busy(seconds: 14))
        XCTAssertEqual(live.observe(status: status(loopLag: 0.2), ownProcess: ("a", true), now: t0, processExists: noProcess), .running)
    }

    func testOneMissedReadIsNotAStop() {
        var live = EngineLiveness()
        live.started(runId: "a")
        live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        XCTAssertEqual(live.observe(status: nil, ownProcess: ("a", true), now: t0.addingTimeInterval(1), processExists: noProcess), .running,
                       "a read that lands while the file is replaced")
    }

    func testSilentWithItsProcessGoneIsGoneAfterTheGrace() {
        var live = EngineLiveness()
        live.started(runId: "a")
        live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        let silent = t0.addingTimeInterval(8)
        XCTAssertEqual(live.observe(status: status(age: 8, at: silent), ownProcess: ("a", false), now: silent, processExists: noProcess), .running)
        let later = silent.addingTimeInterval(EngineLiveness.goneGrace)
        XCTAssertEqual(live.observe(status: status(age: 18, at: later), ownProcess: ("a", false), now: later, processExists: noProcess), .gone)
        XCTAssertFalse(live.state.isActive)
    }

    func testStopOnRequestAndStopWithACode() {
        var live = EngineLiveness()
        live.started(runId: "a")
        live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        live.stopRequested(at: t0)
        XCTAssertEqual(live.observe(status: status("stopped", stopCode: "requested", stopReason: "stop file"), ownProcess: ("a", true),
                                    now: t0.addingTimeInterval(3), processExists: noProcess),
                       .stopped(.init(code: "requested", reason: "stop file", requested: true)),
                       "stopped, even while the launcher shell is still alive")

        var other = EngineLiveness()
        other.started(runId: "b")
        other.observe(status: status(run: "b"), ownProcess: ("b", true), now: t0, processExists: noProcess)
        XCTAssertEqual(other.observe(status: status("stopped", run: "b", stopCode: "loops_failing", stopReason: "the engine's loops keep failing"),
                                     ownProcess: ("b", false), now: t0, processExists: noProcess),
                       .stopped(.init(code: "loops_failing", reason: "the engine's loops keep failing", requested: false)))
    }

    func testAStopFromAnEngineWithoutCodesStillCountsAsAsked() {
        var live = EngineLiveness()
        live.observe(status: status(run: nil), ownProcess: nil, now: t0, processExists: noProcess)
        XCTAssertEqual(live.state, .running, "an engine from before run ids is taken over by the old age rule")
        XCTAssertEqual(live.observe(status: status("stopped", run: nil, stopReason: "stop file"), ownProcess: nil, now: t0, processExists: noProcess),
                       .stopped(.init(code: nil, reason: "stop file", requested: true)))
    }

    func testStopHasAVisibleDeadline() {
        var live = EngineLiveness()
        live.started(runId: "a")
        live.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        live.stopRequested(at: t0)
        let soon = t0.addingTimeInterval(20)
        XCTAssertEqual(live.observe(status: status("stopping", at: soon), ownProcess: ("a", true), now: soon, processExists: noProcess),
                       .stopping(seconds: 20, overdue: false))
        let late = t0.addingTimeInterval(EngineLiveness.stopDeadline + 5)
        XCTAssertEqual(live.observe(status: status("stopping", at: late), ownProcess: ("a", true), now: late, processExists: noProcess),
                       .stopping(seconds: Int(EngineLiveness.stopDeadline) + 5, overdue: true))

        var duel = EngineLiveness()
        duel.started(runId: "a")
        duel.observe(status: status(), ownProcess: ("a", true), now: t0, processExists: noProcess)
        duel.stopRequested(at: t0, inDuel: true)
        XCTAssertEqual(duel.observe(status: status(at: late), ownProcess: ("a", true), now: late, processExists: noProcess),
                       .stopping(seconds: Int(EngineLiveness.stopDeadline) + 5, overdue: false), "a duel is played out first")
    }

    func testASecondStartGivesWayToTheEngineAlreadyThere() {
        var live = EngineLiveness()
        live.started(runId: "new")
        let old = status(run: "old", hostPid: 4242)
        XCTAssertEqual(live.observe(status: old, ownProcess: ("new", true), now: t0, processExists: anyProcess), .starting,
                       "the new engine waits for the old one to let go")
        XCTAssertEqual(live.observe(status: old, ownProcess: ("new", false), now: t0, processExists: anyProcess), .anotherEngine)
        live.reset()
        XCTAssertEqual(live.observe(status: old, ownProcess: ("new", false), now: t0, processExists: anyProcess), .running,
                       "then the window follows the engine that kept the game")
        XCTAssertEqual(live.runId, "old")
    }

    func testAnEngineThatCouldNotGetTheGameSaysSo() {
        var live = EngineLiveness()
        live.started(runId: "new")
        XCTAssertEqual(live.observe(status: status("stopped", run: "new", stopCode: "another_engine", stopReason: "another engine is already attached to the game"),
                                    ownProcess: ("new", false), now: t0, processExists: noProcess), .anotherEngine)
    }

    func testAnEngineThatStoppedReportingButStillRunsIsTakenOver() {
        // Holding the game while silent is what made the next Start fail with "another engine".
        var live = EngineLiveness()
        let orphan = status(run: "old", age: 300, hostPid: 777)
        XCTAssertEqual(live.observe(status: orphan, ownProcess: nil, now: t0, processExists: anyProcess), .busy(seconds: 300))
        XCTAssertTrue(live.state.isActive, "so the window offers Stop")
        var none = EngineLiveness()
        XCTAssertEqual(none.observe(status: orphan, ownProcess: nil, now: t0, processExists: noProcess), .idle,
                       "a stale file with its process gone is just a leftover file")
        XCTAssertEqual(none.observe(status: status("stopped", run: "old"), ownProcess: nil, now: t0, processExists: anyProcess), .idle,
                       "a stopped engine whose launcher lives on is not taken over")
    }

    func testAnEngineReplacedFromATerminalIsFollowed() {
        var live = EngineLiveness()
        live.observe(status: status(run: "first"), ownProcess: nil, now: t0, processExists: noProcess)
        XCTAssertEqual(live.observe(status: status(run: "second"), ownProcess: nil, now: t0, processExists: noProcess), .running)
        XCTAssertEqual(live.runId, "second")
    }

    func testHoldsReadAsAPause() throws {
        let text = #"{"phase": "running", "updated": 1, "questing": true, "holds": [{"name": "side_quest_hunt", "reason": "looking for a side quest", "seconds": 40, "limit": 360}, {"name": "world_trip", "reason": "going to another world", "seconds": 3}]}"#
        let held = try JSONDecoder().decode(EngineStatus.self, from: Data(text.utf8))
        XCTAssertEqual(held.pauseText, "Paused: looking for a side quest (40 s) +1 more")
        let wall = try JSONDecoder().decode(EngineStatus.self, from: Data(#"{"phase": "running", "updated": 1, "holds": [{"name": "membership_wall", "reason": "stopped at a membership wall", "seconds": 900, "detail": "Colossus Boulevard"}]}"#.utf8))
        XCTAssertEqual(wall.pauseText, "Paused: stopped at a membership wall: Colossus Boulevard", "a lasting hold shows no seconds")
        let none = try JSONDecoder().decode(EngineStatus.self, from: Data(#"{"phase": "running", "updated": 1, "holds": []}"#.utf8))
        XCTAssertNil(none.pauseText)
    }

    func testTheRunIdGoesToTheEngineInItsEnvironment() throws {
        let layout = EngineLayout.checkout(URL(fileURLWithPath: "/tmp/nowhere"))
        let engine = DeimosEngine(layout: layout, runDirectory: URL(fileURLWithPath: "/tmp/nowhere/run"))
        XCTAssertEqual(engine.environment(base: [:], runId: "abc")["WIZARDMODE_RUN_ID"], "abc")
        XCTAssertNil(engine.environment(base: ["WIZARDMODE_RUN_ID": "stale"])["WIZARDMODE_RUN_ID"], "never an earlier run's id")
        XCTAssertNil(engine.ownRun)
    }
}
