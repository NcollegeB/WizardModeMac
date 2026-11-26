import XCTest
@testable import WizardModeCore

final class EngineRestartPolicyTests: XCTestCase {
    func testFixableStopsAreRestarted() {
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting(nil))
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting("engine error: ValueError"))
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting("the engine's loops keep failing"))
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting("the game client did not start"))
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting("the game closed too often; not starting it again"))
    }

    func testStopsThatNeedTheUserAreLeftAlone() {
        for reason in ["stop file", "time limit", "objective changed", "left Wizard City: Krokotopia/KT_Hub",
                       "next objective needs the Spiral door; stopping inside Wizard City",
                       "another engine is already attached to the game",
                       "automatic login did not reach the character screen; check the saved login",
                       "automatic login could not fill the login screen; log in by hand, then press Start again",
                       "the game closed during login; not starting it again", "the game closed"] {
            XCTAssertFalse(EngineRestartPolicy.isWorthRestarting(reason), reason)
        }
    }

    func testOnlyWhenTheSettingIsOn() {
        var policy = EngineRestartPolicy()
        XCTAssertFalse(policy.shouldRestart(reason: nil, enabled: false))
        XCTAssertTrue(policy.recent.isEmpty)
    }

    func testAtMostThreeAnHour() {
        var policy = EngineRestartPolicy()
        let start = Date(timeIntervalSince1970: 1_000_000)
        for minute in [0, 11, 22] {
            XCTAssertTrue(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(Double(minute) * 60)))
        }
        XCTAssertFalse(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(40 * 60)))
        XCTAssertTrue(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(61 * 60)))
    }

    func testStopCodesDecideWhenTheEngineGivesOne() {
        for code in ["engine_error", "loops_failing", "client_not_started", "closed_too_often"] {
            XCTAssertTrue(EngineRestartPolicy.isWorthRestarting(code: code, reason: "anything"), code)
        }
        for code in ["requested", "time_limit", "objective_changed", "membership_wall", "spiral_door", "login_failed",
                     "game_closed", "game_closed_during_login", "another_engine", "other"] {
            XCTAssertFalse(EngineRestartPolicy.isWorthRestarting(code: code, reason: "engine error: but the code says otherwise"), code)
        }
        XCTAssertTrue(EngineRestartPolicy.isWorthRestarting(code: nil, reason: "engine error: ValueError"), "an older engine without codes")
        XCTAssertFalse(EngineRestartPolicy.isWorthRestarting(code: "", reason: "stop file"))
    }

    func testTheSameFailureRightAfterARestartIsNotRestartedAgain() {
        var policy = EngineRestartPolicy()
        let start = Date(timeIntervalSince1970: 1_000_000)
        XCTAssertTrue(policy.shouldRestart(code: "loops_failing", reason: "the engine's loops keep failing", enabled: true, now: start))
        XCTAssertFalse(policy.shouldRestart(code: "loops_failing", reason: "the engine's loops keep failing", enabled: true,
                                            now: start.addingTimeInterval(5 * 60)), "no restart loop into the same failure")
        XCTAssertTrue(policy.shouldRestart(code: "engine_error", reason: "engine error: KeyError", enabled: true,
                                           now: start.addingTimeInterval(6 * 60)), "a different failure is still restarted")
        XCTAssertTrue(policy.shouldRestart(code: "engine_error", reason: "engine error: KeyError", enabled: true,
                                           now: start.addingTimeInterval(17 * 60)), "the same failure much later is")
    }
}
