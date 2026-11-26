import Foundation
import IOKit.ps
import IOKit.pwr_mgt

/// Keeps the Mac from going to sleep by itself while the engine runs: about 25 minutes of one
/// night's run were lost to sleep (stability plan 2026-11-26). The display may still go dark.
/// `pmset -g assertions` lists it as "WizardModeMac: the engine is running". A closed lid on
/// battery still puts a Mac laptop to sleep; the window says so while that could happen.
final class KeepAwake {
    private var assertion: IOPMAssertionID = 0
    private(set) var holding = false

    func hold(_ wanted: Bool) {
        if wanted, !holding {
            var id: IOPMAssertionID = 0
            let result = IOPMAssertionCreateWithName(kIOPMAssertionTypePreventUserIdleSystemSleep as CFString,
                                                     IOPMAssertionLevel(kIOPMAssertionLevelOn),
                                                     "WizardModeMac: the engine is running" as CFString, &id)
            if result == kIOReturnSuccess { assertion = id; holding = true }
        } else if !wanted, holding {
            IOPMAssertionRelease(assertion)
            holding = false
        }
    }

    deinit { if holding { IOPMAssertionRelease(assertion) } }

    /// True while the Mac runs on its battery.
    static var onBattery: Bool {
        guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
              let source = IOPSGetProvidingPowerSourceType(info)?.takeUnretainedValue() else { return false }
        return (source as String) == kIOPSBatteryPowerValue
    }
}
