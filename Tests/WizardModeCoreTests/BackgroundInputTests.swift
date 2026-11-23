import XCTest
import ApplicationServices
@testable import WizardModeCore

final class BackgroundInputTests: XCTestCase {
    let window = WizardWindow(id: 42, pid: 17, bundleID: "verified.test", title: "Wizard101",
                              frame: CGRect(x: 100, y: 200, width: 1000, height: 800), isOnScreen: true)
    let bounds = CGRect(x: 0.1, y: 0.1, width: 0.1, height: 0.05)

    func testExactLabelAndBoundsPressOneAddressedControl() throws {
        let backend = FakeAccessibility()
        try BackgroundInput.press(" CAST   SPELL ", bounds: bounds, in: window, using: backend)
        XCTAssertEqual(backend.pressed, [1]); XCTAssertEqual(backend.validations, 2)
    }

    func testPermissionRefusesBeforeAnyWindowQuery() throws {
        let backend = FakeAccessibility(); backend.trusted = false
        XCTAssertEqual(try BackgroundInput.inspect(window, using: backend).accessibilityTrusted, false)
        assertError(.permissionDenied, backend) { try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend) }
        XCTAssertEqual(backend.validations, 0)
    }

    func testInspectionReportsUnsupportedCustomRenderedSurface() throws {
        let backend = FakeAccessibility(); backend.items = []
        let result = try BackgroundInput.inspect(window, using: backend)
        XCTAssertEqual(result.actionableElements, 0)
        XCTAssertTrue(result.message.contains("unsupported")); XCTAssertTrue(backend.pressed.isEmpty)
    }

    func testStaleWindowRefusedInitiallyAndImmediatelyBeforeAction() {
        for failingValidation in [1, 2] {
            let backend = FakeAccessibility(); backend.failValidation = failingValidation
            assertError(.staleWindow, backend) { try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend) }
        }
    }

    func testInvalidOCRBoundsRefused() {
        for invalid in [CGRect.zero, CGRect(x: -0.1, y: 0, width: 0.2, height: 0.1),
                        CGRect(x: 0.9, y: 0.1, width: 0.2, height: 0.1),
                        CGRect(x: .nan, y: 0.1, width: 0.2, height: 0.1)] {
            let backend = FakeAccessibility()
            assertError(.invalidBounds, backend) { try BackgroundInput.press("Cast Spell", bounds: invalid, in: window, using: backend) }
        }
    }

    func testLabelsAreExactAndCoordinatesMustMatch() {
        let backend = FakeAccessibility()
        assertError(.unsupportedControl, backend) { try BackgroundInput.press("Cast", bounds: bounds, in: window, using: backend) }
        assertError(.unsupportedControl, backend) { try BackgroundInput.press("Cast Spell", bounds: CGRect(x:0.7,y:0.7,width:0.1,height:0.1), in: window, using: backend) }
    }

    func testDisabledUnsupportedAndWindowChromeRefused() {
        for control in [control(enabled:false), control(supportsPress:false), control(role:kAXStaticTextRole as String),
                        control(subrole:kAXCloseButtonSubrole as String), control(subrole:kAXMinimizeButtonSubrole as String)] {
            let backend = FakeAccessibility(); backend.items = [control]
            assertError(.unsupportedControl, backend) { try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend) }
        }
    }

    func testAmbiguousControlsNeverPress() {
        let backend = FakeAccessibility(); backend.items.append(control(id:2))
        assertError(.ambiguousControl, backend) { try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend) }
    }

    func testRefreshChangesRefused() {
        for updated in [control(title:"Other"), control(enabled:false), control(frame:CGRect(x:300,y:300,width:100,height:60))] {
            let backend = FakeAccessibility(); backend.refreshed = updated
            assertError(.changedControl, backend) { try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend) }
        }
    }

    func testFailedAXActionIsNotRetried() {
        let backend = FakeAccessibility(); backend.failPress = true
        XCTAssertThrowsError(try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend)) {
            XCTAssertEqual($0 as? BackgroundInputError, .actionFailed(-25204))
        }
        XCTAssertEqual(backend.pressed, [1])
    }

    func testFocusOrPointerChangeStopsWithoutRestoration() {
        for state in [BackgroundDesktopState(frontmostPID:18,pointer:CGPoint(x:5,y:7)),
                      BackgroundDesktopState(frontmostPID:99,pointer:CGPoint(x:6,y:7))] {
            let backend = FakeAccessibility(); backend.after = state
            XCTAssertThrowsError(try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend)) {
                XCTAssertEqual($0 as? BackgroundInputError, .desktopChanged)
            }
            XCTAssertEqual(backend.pressed, [1])
        }
    }

    func testCancelledTaskDoesNotPress() async throws {
        let backend = FakeAccessibility()
        let task = Task {
            withUnsafeCurrentTask { $0?.cancel() }
            XCTAssertThrowsError(try BackgroundInput.press("Cast Spell", bounds: bounds, in: window, using: backend)) {
                XCTAssertEqual($0 as? BackgroundInputError, .cancelled)
            }
        }
        try await task.value; XCTAssertTrue(backend.pressed.isEmpty)
    }

    private func assertError(_ expected: BackgroundInputError, _ backend: FakeAccessibility, _ body: () throws -> Void) {
        XCTAssertThrowsError(try body()) { XCTAssertEqual($0 as? BackgroundInputError, expected) }
        XCTAssertTrue(backend.pressed.isEmpty)
    }
}

private func control(id:Int=1,title:String="Cast Spell",role:String=kAXButtonRole as String,subrole:String="",
                     frame:CGRect=CGRect(x:190,y:270,width:140,height:70),enabled:Bool=true,supportsPress:Bool=true) -> BackgroundControl {
    .init(id:id,title:title,detail:"",role:role,subrole:subrole,frame:frame,enabled:enabled,supportsPress:supportsPress)
}

private final class FakeAccessibility: BackgroundAccessibility {
    var trusted = true
    var items = [control()]
    var validations = 0
    var failValidation: Int?
    var refreshed: BackgroundControl?
    var failPress = false
    var pressed: [Int] = []
    var after: BackgroundDesktopState?
    func validate(_ window: WizardWindow) throws {
        validations += 1
        if validations == failValidation { throw BackgroundInputError.staleWindow }
    }
    func controls(in window: WizardWindow) throws -> [BackgroundControl] { items }
    func refresh(_ item: BackgroundControl, in window: WizardWindow) throws -> BackgroundControl { refreshed ?? item }
    func press(_ item: BackgroundControl) throws {
        pressed.append(item.id)
        if failPress { throw BackgroundInputError.actionFailed(-25204) }
    }
    func desktopState() -> BackgroundDesktopState {
        if !pressed.isEmpty, let after { return after }
        return .init(frontmostPID:99,pointer:CGPoint(x:5,y:7))
    }
}
