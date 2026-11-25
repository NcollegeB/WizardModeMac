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
        for minute in 0..<EngineRestartPolicy.perHour {
            XCTAssertTrue(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(Double(minute) * 60)))
        }
        XCTAssertFalse(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(30 * 60)))
        XCTAssertTrue(policy.shouldRestart(reason: nil, enabled: true, now: start.addingTimeInterval(61 * 60)))
    }
}
