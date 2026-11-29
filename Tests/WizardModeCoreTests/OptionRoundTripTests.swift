import XCTest
@testable import WizardModeCore

/// Every option, each way: the window's value goes into the control file and the launch
/// arguments, and comes back from the engine's status as the same value. With
/// Tests/EngineTests/test_app_options.py (the engine's side of the same names), this is the
/// automated part of "test every option on and off"; what is left is looking at the window.
final class OptionRoundTripTests: XCTestCase {
    private func json(_ flags: EngineFlags) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(flags)) as? [String: Any])
    }

    /// The same options with `key` set the other way, or nil when it has only one value.
    private func flipped(_ object: [String: Any], _ key: String) -> [String: Any]? {
        var object = object
        switch object[key] {
        case let value as Bool: object[key] = !value
        case let value as String where key == "travelMode":
            object[key] = EngineFlags.travelModes.first { $0 != value }
        case let value as String where key == "teamUpWaitMinutes":
            object[key] = EngineFlags.teamUpWaits.first { $0 != value }
        case is String where key == "combatMode":
            return nil  // one choice left in the app ("auto")
        case is String:
            object[key] = "Krokotopia"  // a free-text choice, such as a world's key
        default: return nil
        }
        return object
    }

    func testEveryOptionRoundTripsBothWays() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("options " + UUID().uuidString)
        addTeardownBlock { try? FileManager.default.removeItem(at: root) }
        let engine = DeimosEngine(layout: .checkout(root), runDirectory: root.appendingPathComponent("run"))
        for start in [EngineFlags(), EngineFlags(questing: false, combat: false, dialogue: false, sideQuests: false, potions: false,
                                                 healthGuard: false, restartFrozenGame: true, teamUpAfterLoss: true, teamUpAlways: false,
                                                 stayInWorld: true, member: true, spellTraining: false, autoEquip: false, smartCombat: false, travelMode: "walk")] {
            let base = try json(start)
            var covered: [String] = []
            for key in base.keys.sorted() {
                guard let object = flipped(base, key) else { continue }
                let changed = try JSONDecoder().decode(EngineFlags.self, from: JSONSerialization.data(withJSONObject: object))
                XCTAssertNotEqual(changed, start, "\(key) survives decoding")

                try engine.setFlags(changed)
                let written = try JSONDecoder().decode(EngineFlags.self, from: Data(contentsOf: engine.controlFile))
                XCTAssertEqual(written, changed, "\(key) reaches the control file")

                if !key.hasSuffix("DryRun") {
                    // The dry runs left the app; they ride on their feature's switch.
                    XCTAssertNotEqual(changed.launchArguments, start.launchArguments, "\(key) reaches the engine's arguments")
                }

                var status = object
                status["phase"] = "running"; status["updated"] = 1
                let reported = try JSONDecoder().decode(EngineStatus.self, from: JSONSerialization.data(withJSONObject: status))
                XCTAssertEqual(reported.flags(over: start), changed, "\(key) comes back from the engine's status")
                covered.append(key)
            }
            XCTAssertGreaterThanOrEqual(covered.count, 15, "every switch was tried: \(covered)")
        }
    }
}
