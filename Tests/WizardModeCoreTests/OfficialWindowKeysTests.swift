import XCTest
import CoreGraphics
@testable import WizardModeCore

private actor KeyTestGate {
    private var open: Bool
    private var waiters: [CheckedContinuation<Void, Never>] = []
    init(open: Bool = false) { self.open = open }
    func wait() async {
        if open { return }
        await withCheckedContinuation { waiters.append($0) }
    }
    func release() {
        open = true
        let pending = waiters; waiters.removeAll()
        for waiter in pending { waiter.resume() }
    }
}

private actor KeyTestFlag {
    private(set) var value = false
    func set() { value = true }
}

private final class CurrentWindowFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var current = true
    func read() -> Bool { lock.lock(); defer { lock.unlock() }; return current }
    func invalidate() { lock.lock(); current = false; lock.unlock() }
}

private actor FakeOfficialKeys: OfficialKeyTransport {
    let inspected = KeyTestGate()
    let pulsed = KeyTestGate()
    let inspectGate: KeyTestGate
    let pulseGate: KeyTestGate
    let candidates: [RuntimeKeyWindow]
    let failsRelease: Bool
    let wrongAction: Bool
    let failure: OfficialKeyError?
    private(set) var inspectCount = 0
    private(set) var pulseCount = 0
    private(set) var signal: KeyCancellation?

    init(candidates: [RuntimeKeyWindow], pauseInspect: Bool = false, pausePulse: Bool = false,
         failsRelease: Bool = false, wrongAction: Bool = false, failure: OfficialKeyError? = nil) {
        self.candidates = candidates; self.failsRelease = failsRelease
        self.wrongAction = wrongAction; self.failure = failure
        inspectGate = KeyTestGate(open: !pauseInspect); pulseGate = KeyTestGate(open: !pausePulse)
    }
    func inspect() async throws -> [RuntimeKeyWindow] {
        inspectCount += 1; await inspected.release(); await inspectGate.wait(); return candidates
    }
    func pulse(_ action: OfficialKeyAction, target: RuntimeKeyWindow,
               cancellation: KeyCancellation) async throws -> OfficialKeyReceipt {
        pulseCount += 1; signal = cancellation
        await pulsed.release(); await pulseGate.wait()
        if let failure { throw failure }
        return OfficialKeyReceipt(action: wrongAction ? .interact : action,
            keyDownQueued: true, keyUpQueued: !failsRelease, cancelled: cancellation.isCancelled,
            targetChanged: false, heldMilliseconds: 20, gameEffectConfirmed: false,
            pointerUnchanged: true, foregroundUnchanged: true)
    }
    func pollContext() { signal?.pollContext() }
    func waitForCancellation() async -> Bool {
        for _ in 0..<10_000 {
            if signal?.isCancelled == true { return true }
            await Task.yield()
        }
        return false
    }
}

final class OfficialWindowKeysTests: XCTestCase {
    private func window() -> WizardWindow {
        .init(id: 42, pid: 17, bundleID: "verified.test", title: "Wizard101",
              frame: CGRect(x: 100, y: 200, width: 1000, height: 800), isOnScreen: true)
    }
    private func target(_ hwnd: UInt32 = 123, title: String = "Wizard101",
                        outer: [Int] = [100, 200, 1100, 1000]) -> RuntimeKeyWindow {
        .init(hwnd: hwnd, pid: 33, title: title, client: [0, 0, 1000, 800], outer: outer)
    }
    private func failure<T>(_ task: Task<T, Error>, file: StaticString = #filePath, line: UInt = #line) async -> Error? {
        do { _ = try await task.value; XCTFail("Expected rejection", file: file, line: line); return nil }
        catch { return error }
    }

    func testNormalPulseReceiptDoesNotClaimObservedGameEffect() async throws {
        let fake = FakeOfficialKeys(candidates: [target()])
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let receipt = try await input.perform(.forward, in: window())
        XCTAssertTrue(receipt.keyDownQueued); XCTAssertTrue(receipt.keyUpQueued)
        XCTAssertFalse(receipt.gameEffectConfirmed)
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 1)
        XCTAssertLessThanOrEqual(OfficialKeyAction.forward.maximumPulseMilliseconds, 160)
    }
    func testStopDuringReadOnlyInspectPreventsPulse() async {
        let fake = FakeOfficialKeys(candidates: [target()], pauseInspect: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.inspected.wait()
        try? await input.stop()
        await fake.inspectGate.release()
        let error = await failure(task)
        XCTAssertEqual(error as? OfficialKeyError, .staleWindow)
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 0)
    }
    func testStopDuringPulseWaitsForReleaseAndBlocksConcurrentPerform() async throws {
        let fake = FakeOfficialKeys(candidates: [target()], pausePulse: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.pulsed.wait()
        let ended = KeyTestFlag()
        let stop = Task { try await input.stop(); await ended.set() }
        let cancelled = await fake.waitForCancellation(); XCTAssertTrue(cancelled)
        let earlyEnd = await ended.value; XCTAssertFalse(earlyEnd)
        do { _ = try await input.perform(.interact, in: window()); XCTFail("Concurrent action entered") }
        catch { XCTAssertEqual(error as? OfficialKeyError, .busy) }
        await fake.pulseGate.release()
        try await stop.value
        let error = await failure(task); XCTAssertTrue(error is CancellationError)
        let complete = await ended.value; XCTAssertTrue(complete)
        let receipt = await input.lastReceipt; XCTAssertEqual(receipt?.keyUpQueued, true)
    }
    func testTaskCancellationDuringPulseAwaitsRelease() async {
        let fake = FakeOfficialKeys(candidates: [target()], pausePulse: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let ended = KeyTestFlag()
        let task = Task {
            do { let result = try await input.perform(.forward, in: window()); await ended.set(); return result }
            catch { await ended.set(); throw error }
        }
        await fake.pulsed.wait(); task.cancel()
        let cancelled = await fake.waitForCancellation(); XCTAssertTrue(cancelled)
        let earlyEnd = await ended.value; XCTAssertFalse(earlyEnd)
        await fake.pulseGate.release()
        let error = await failure(task); XCTAssertTrue(error is CancellationError)
    }
    func testAlreadyCancelledTaskNeverInspectsOrPulses() async {
        let fake = FakeOfficialKeys(candidates: [target()])
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let launch = KeyTestGate()
        let task = Task { await launch.wait(); return try await input.perform(.forward, in: window()) }
        task.cancel(); await launch.release()
        let error = await failure(task); XCTAssertTrue(error is CancellationError)
        let inspections = await fake.inspectCount, pulses = await fake.pulseCount
        XCTAssertEqual(inspections, 0); XCTAssertEqual(pulses, 0)
    }
    func testCancellationDuringInspectNeverPulses() async {
        let fake = FakeOfficialKeys(candidates: [target()], pauseInspect: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.inspected.wait(); task.cancel(); await fake.inspectGate.release()
        let error = await failure(task); XCTAssertTrue(error is CancellationError)
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 0)
    }
    func testFailedReleaseLatchesAndRefusesSubsequentKey() async {
        let fake = FakeOfficialKeys(candidates: [target()], failsRelease: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        for _ in 0..<2 {
            do { _ = try await input.perform(.forward, in: window()); XCTFail("Unconfirmed release accepted") }
            catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong failure: \(error)") } }
        }
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 1)
    }
    func testTransportReleaseErrorAlsoLatches() async {
        let fake = FakeOfficialKeys(candidates: [target()], failure: .releaseUnconfirmed("test timeout"))
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        for _ in 0..<2 {
            do { _ = try await input.perform(.forward, in: window()); XCTFail("Release failure accepted") }
            catch { XCTAssertEqual(error as? OfficialKeyError, .releaseUnconfirmed("test timeout")) }
        }
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 1)
    }
    func testAmbiguousMissingAndWrongGeometryNeverPulse() async {
        for candidates in [[RuntimeKeyWindow](), [target(), target(456)],
                           [target(title: "Other")], [target(outer: [101, 200, 1101, 1000])]] {
            let fake = FakeOfficialKeys(candidates: candidates)
            let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
            do { _ = try await input.perform(.forward, in: window()); XCTFail("Bad match accepted") }
            catch { XCTAssertEqual(error as? OfficialKeyError, .ambiguousTarget) }
            let calls = await fake.pulseCount; XCTAssertEqual(calls, 0)
        }
    }
    func testWindowChangingDuringInspectionNeverPulses() async {
        let current = CurrentWindowFlag()
        let fake = FakeOfficialKeys(candidates: [target()], pauseInspect: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in current.read() })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.inspected.wait(); current.invalidate(); await fake.inspectGate.release()
        let error = await failure(task); XCTAssertEqual(error as? OfficialKeyError, .staleWindow)
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 0)
    }
    func testStaleWindowBeforeInspectionDoesNoWork() async {
        let fake = FakeOfficialKeys(candidates: [target()])
        let input = OfficialWindowKeys(transport: fake, validate: { _ in false })
        do { _ = try await input.perform(.forward, in: window()); XCTFail("Stale target accepted") }
        catch { XCTAssertEqual(error as? OfficialKeyError, .staleWindow) }
        let calls = await fake.inspectCount; XCTAssertEqual(calls, 0)
    }
    func testUnexpectedActionReceiptIsNotTreatedAsMatchingRelease() async {
        let fake = FakeOfficialKeys(candidates: [target()], wrongAction: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        do { _ = try await input.perform(.forward, in: window()); XCTFail("Wrong action receipt accepted") }
        catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong failure") } }
    }
    func testStopAlsoRejectsReceiptForDifferentActiveAction() async {
        let fake = FakeOfficialKeys(candidates: [target()], pausePulse: true, wrongAction: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.pulsed.wait()
        let stop = Task { try await input.stop() }
        let cancelled = await fake.waitForCancellation(); XCTAssertTrue(cancelled)
        await fake.pulseGate.release()
        do { try await stop.value; XCTFail("Stop accepted a different key's release receipt") }
        catch { guard case .releaseUnconfirmed = error as? OfficialKeyError else { return XCTFail("Wrong failure") } }
        _ = await failure(task)
    }

    func testForegroundGameRefusedBeforeInspection() async {
        let fake = FakeOfficialKeys(candidates: [target()])
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true }, background: { _ in false })
        do { _ = try await input.perform(.forward, in: window()); XCTFail("Foreground input accepted") }
        catch { guard case .refused = error as? OfficialKeyError else { return XCTFail("Wrong failure") } }
        let calls = await fake.inspectCount; XCTAssertEqual(calls, 0)
    }
    func testGameBecomingForegroundDuringInspectNeverPulses() async {
        let background = CurrentWindowFlag()
        let fake = FakeOfficialKeys(candidates: [target()], pauseInspect: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true }, background: { _ in background.read() })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.inspected.wait(); background.invalidate(); await fake.inspectGate.release()
        let error = await failure(task); XCTAssertEqual(error as? OfficialKeyError, .staleWindow)
        let calls = await fake.pulseCount; XCTAssertEqual(calls, 0)
    }
    func testGameBecomingForegroundDuringPulseSignalsCancellationAndWaitsRelease() async {
        let background = CurrentWindowFlag()
        let fake = FakeOfficialKeys(candidates: [target()], pausePulse: true)
        let input = OfficialWindowKeys(transport: fake, validate: { _ in true }, background: { _ in background.read() })
        let task = Task { try await input.perform(.forward, in: window()) }
        await fake.pulsed.wait(); background.invalidate(); await fake.pollContext()
        let cancelled = await fake.waitForCancellation(); XCTAssertTrue(cancelled)
        await fake.pulseGate.release()
        let error = await failure(task); XCTAssertTrue(error is CancellationError)
        let receipt = await input.lastReceipt; XCTAssertEqual(receipt?.keyUpQueued, true)
    }

}
