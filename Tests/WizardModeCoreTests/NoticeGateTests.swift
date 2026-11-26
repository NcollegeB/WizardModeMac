import XCTest
@testable import WizardModeCore

final class NoticeGateTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_800_000_000)

    func testTenIdenticalNoticesShowAsOne() {
        var gate = NoticeGate()
        var posted: [NoticeGate.Notice] = []
        for second in 0..<10 {
            if let notice = gate.admit("Screen watch: picture unchanged for \(20 + second) s.", now: t0.addingTimeInterval(Double(second) * 5)) {
                posted.append(notice)
            }
        }
        XCTAssertEqual(posted, [NoticeGate.Notice(text: "Screen watch: picture unchanged for 20 s.", sound: true)])
    }

    func testARepeatAfterTheWindowSaysHowOftenItCame() {
        var gate = NoticeGate()
        _ = gate.admit("The game shows a crash box.", now: t0)
        XCTAssertNil(gate.admit("The game shows a crash box.", now: t0.addingTimeInterval(60)))
        XCTAssertNil(gate.admit("The game shows a crash box.", now: t0.addingTimeInterval(120)))
        let later = gate.admit("The game shows a crash box.", now: t0.addingTimeInterval(NoticeGate.repeatWindow + 1))
        XCTAssertEqual(later?.text, "The game shows a crash box. (2 more times since the last notice)")
    }

    func testABurstIsCappedAndTheNextNoticeSaysSo() {
        var gate = NoticeGate()
        let shown = (0..<6).compactMap { gate.admit("Notice number \(["a", "b", "c", "d", "e", "f"][$0])", now: t0.addingTimeInterval(Double($0))) }
        XCTAssertEqual(shown.count, NoticeGate.perMinute)
        let next = gate.admit("The engine stopped: engine error", now: t0.addingTimeInterval(61))
        XCTAssertEqual(next?.text, "The engine stopped: engine error 3 other notices were held back; the activity log has them all.")
    }

    func testTheSoundPlaysAtMostEveryTwoMinutes() {
        var gate = NoticeGate()
        XCTAssertEqual(gate.admit("first", now: t0)?.sound, true)
        XCTAssertEqual(gate.admit("second", now: t0.addingTimeInterval(30))?.sound, false)
        XCTAssertEqual(gate.admit("third", now: t0.addingTimeInterval(NoticeGate.soundGap + 1))?.sound, true)
    }
}
