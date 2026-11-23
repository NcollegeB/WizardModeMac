import XCTest
@testable import WizardModeCore

private actor CacheKeys: OfficialKeyTransport {
    var inspections = 0
    var pulses = 0
    var failNext = false
    func failPulse() { failNext = true }
    func inspect() async throws -> [RuntimeKeyWindow] {
        inspections += 1
        return [.init(hwnd: 123, pid: 77, title: "Wizard101", client: [0, 0, 800, 600], outer: [0, 0, 800, 600])]
    }
    func pulse(_ action: OfficialKeyAction, target: RuntimeKeyWindow, cancellation: KeyCancellation) async throws -> OfficialKeyReceipt {
        pulses += 1
        if failNext { failNext = false; throw OfficialKeyError.refused("runtime identity changed") }
        return .init(action: action, keyDownQueued: true, keyUpQueued: true, cancelled: false, targetChanged: false,
                     heldMilliseconds: 30, gameEffectConfirmed: false, pointerUnchanged: true, foregroundUnchanged: true)
    }
}

final class OfficialKeyBindingCacheTests: XCTestCase {
    private func window(_ id: UInt32 = 42) -> WizardWindow {
        .init(id: id, pid: 17, bundleID: "verified.test", title: "Wizard101",
              frame: CGRect(x: 0, y: 0, width: 800, height: 600), isOnScreen: true)
    }

    func testRepeatedActionsReuseOnlyBindingAndStillInvokeSender() async throws {
        let transport = CacheKeys(); let keys = OfficialWindowKeys(transport: transport, validate: { _ in true })
        for _ in 0..<3 { _ = try await keys.perform(.diagnosticBackpack, in: window()) }
        let inspections = await transport.inspections; let pulses = await transport.pulses
        XCTAssertEqual(inspections, 1); XCTAssertEqual(pulses, 3)
    }

    func testStopDropsBindingBeforeNextAction() async throws {
        let transport = CacheKeys(); let keys = OfficialWindowKeys(transport: transport, validate: { _ in true })
        _ = try await keys.perform(.diagnosticBackpack, in: window())
        try await keys.stop()
        _ = try await keys.perform(.diagnosticBackpack, in: window())
        let count = await transport.inspections; XCTAssertEqual(count, 2)
    }

    func testChangedNativeWindowDropsBinding() async throws {
        let transport = CacheKeys(); let keys = OfficialWindowKeys(transport: transport, validate: { _ in true })
        _ = try await keys.perform(.diagnosticBackpack, in: window())
        _ = try await keys.perform(.diagnosticBackpack, in: window(43))
        let count = await transport.inspections; XCTAssertEqual(count, 2)
    }

    func testRuntimeRefusalIsNotRetriedAndInvalidatesBinding() async throws {
        let transport = CacheKeys(); let keys = OfficialWindowKeys(transport: transport, validate: { _ in true })
        _ = try await keys.perform(.diagnosticBackpack, in: window())
        await transport.failPulse()
        do { _ = try await keys.perform(.diagnosticBackpack, in: window()); XCTFail("Runtime refusal ignored") }
        catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong failure") } }
        let failedPulses = await transport.pulses; XCTAssertEqual(failedPulses, 2)
        _ = try await keys.perform(.diagnosticBackpack, in: window())
        let inspections = await transport.inspections; XCTAssertEqual(inspections, 2)
    }
}
