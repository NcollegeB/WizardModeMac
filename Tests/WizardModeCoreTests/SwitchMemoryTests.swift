import XCTest
@testable import WizardModeCore

final class SwitchMemoryTests: XCTestCase {
    func testAnEnginePauseIsShownButNeverSaved() {
        // The engine turned questing off for a side-quest hunt (cause E in the stability plan).
        var memory = SwitchMemory(saved: EngineFlags())
        memory.engineReported(EngineFlags(questing: false))
        XCTAssertFalse(memory.shown.questing, "the window shows what the engine has")
        XCTAssertTrue(memory.saved.questing, "the user's switch is untouched")
        memory.engineGone()
        XCTAssertEqual(memory.shown, EngineFlags(), "after a stop the window shows the user's own switches again")
    }

    func testAnEditWhileTheEngineHoldsASwitchSavesOnlyThatEdit() {
        var memory = SwitchMemory(saved: EngineFlags())
        let reported = EngineFlags(questing: false)
        memory.engineReported(reported)
        // The user turns combat off in a window that shows questing off.
        var edited = reported
        edited.combat = false
        XCTAssertTrue(memory.userEdited(from: reported, to: edited))
        XCTAssertEqual(memory.saved, EngineFlags(combat: false), "combat is saved, questing stays on")
        XCTAssertEqual(memory.shown, edited, "the window keeps the engine's questing")
    }

    func testTheUserCanStillTurnASwitchOffThemselves() {
        var memory = SwitchMemory(saved: EngineFlags())
        var edited = EngineFlags()
        edited.questing = false
        XCTAssertTrue(memory.userEdited(from: EngineFlags(), to: edited))
        XCTAssertFalse(memory.saved.questing)
        memory.engineGone()
        XCTAssertFalse(memory.shown.questing)
    }

    func testTurningOnASwitchTheEnginePausedSavesNothingNew() {
        var memory = SwitchMemory(saved: EngineFlags())
        let reported = EngineFlags(questing: false)
        memory.engineReported(reported)
        XCTAssertFalse(memory.userEdited(from: reported, to: EngineFlags()), "questing was already on in the user's settings")
        XCTAssertEqual(memory.saved, EngineFlags())
    }

    func testNoSequenceOfEngineReportsChangesTheSavedSwitches() {
        let mine = EngineFlags(combat: false, travelMode: "walk")
        var memory = SwitchMemory(saved: mine)
        let reports = [EngineFlags(questing: false), EngineFlags(dialogue: false, sideQuests: false),
                       EngineFlags(questing: false, potions: false, travelMode: "jump"), EngineFlags(), mine]
        for report in reports {
            memory.engineReported(report)
            XCTAssertEqual(memory.saved, mine)
        }
        memory.engineGone()
        XCTAssertEqual(memory.shown, mine)
    }

    func testEditsCoverTheTravelPickerAndHiddenSwitches() {
        var memory = SwitchMemory(saved: EngineFlags(autoEquip: true))
        let reported = EngineFlags(questing: false, autoEquip: true, autoEquipDryRun: true)
        memory.engineReported(reported)
        var edited = reported
        edited.travelMode = "walk"
        memory.userEdited(from: reported, to: edited)
        XCTAssertEqual(memory.saved, EngineFlags(autoEquip: true, travelMode: "walk"),
                       "only the picker changed; the engine's questing and dry run are not taken over")
    }

    func testChangedFieldsNamesEverySwitchThatDiffers() {
        XCTAssertEqual(EngineFlags().changedFields(comparedTo: EngineFlags()), [])
        XCTAssertEqual(EngineFlags(questing: false, travelMode: "walk").changedFields(comparedTo: EngineFlags()), ["questing", "travelMode"])
        XCTAssertEqual(EngineFlags().applyingEdit(from: EngineFlags(), to: EngineFlags(potions: false)), EngineFlags(potions: false))
    }
}
