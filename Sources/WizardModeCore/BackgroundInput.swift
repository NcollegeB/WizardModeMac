import AppKit
import ApplicationServices
import CoreGraphics

public struct BackgroundInputInspection: Equatable {
    public let accessibilityTrusted: Bool
    public let actionableElements: Int
    public let message: String
}

public enum BackgroundInputError: Error, LocalizedError, Equatable {
    case permissionDenied
    case staleWindow
    case inaccessibleWindow
    case ambiguousWindow
    case invalidBounds
    case unsupportedControl
    case ambiguousControl
    case changedControl
    case cancelled
    case actionFailed(Int32)
    case desktopChanged

    public var errorDescription: String? {
        switch self {
        case .permissionDenied: return "Accessibility permission is required for addressed control actions."
        case .staleWindow: return "The verified Wizard101 window changed. Observe it again."
        case .inaccessibleWindow: return "Wizard101 does not expose this window through macOS Accessibility."
        case .ambiguousWindow: return "The Accessibility window cannot be matched uniquely."
        case .invalidBounds: return "The observed control bounds are invalid."
        case .unsupportedControl: return "This control does not expose a supported background Accessibility press."
        case .ambiguousControl: return "More than one accessible control matches the observation."
        case .changedControl: return "The observed accessible control changed before the action."
        case .cancelled: return "The background action was cancelled."
        case .actionFailed(let code): return "The Accessibility press returned error \(code). It will not be retried automatically."
        case .desktopChanged: return "The application changed focus or the pointer during its action. Background input stopped."
        }
    }
}

/// Only addressed AXPress is implemented. No coordinate events, focus changes,
/// physical pointer moves, private AX window IDs, or global event fallback.
public enum BackgroundInput {
    public static func inspect(_ window: WizardWindow) throws -> BackgroundInputInspection {
        try inspect(window, using: MacBackgroundAccessibility())
    }

    /// `bounds` are normalized top-left coordinates in the observed game window.
    /// A successful AX reply means the request was delivered, not that game state
    /// changed. The caller must observe again before considering another action.
    public static func press(_ label: String, bounds: CGRect, in window: WizardWindow) throws {
        try press(label, bounds: bounds, in: window, using: MacBackgroundAccessibility())
    }

    static func inspect(_ window: WizardWindow, using backend: BackgroundAccessibility) throws -> BackgroundInputInspection {
        guard backend.trusted else {
            return .init(accessibilityTrusted: false, actionableElements: 0,
                         message: BackgroundInputError.permissionDenied.localizedDescription)
        }
        try backend.validate(window)
        let count = try backend.controls(in: window).filter(\.actionable).count
        return .init(accessibilityTrusted: true, actionableElements: count,
                     message: count == 0
                     ? "No labelled background controls are exposed. Custom-rendered game controls may be unsupported."
                     : "\(count) labelled Accessibility controls found. Each action still requires an exact observed match.")
    }

    static func press(_ label: String, bounds: CGRect, in window: WizardWindow, using backend: BackgroundAccessibility) throws {
        guard backend.trusted else { throw BackgroundInputError.permissionDenied }
        guard !Task.isCancelled else { throw BackgroundInputError.cancelled }
        guard [bounds.minX, bounds.minY, bounds.width, bounds.height].allSatisfy(\.isFinite),
              bounds.width > 0, bounds.height > 0, bounds.minX >= 0, bounds.minY >= 0,
              bounds.maxX <= 1, bounds.maxY <= 1, !label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        else { throw BackgroundInputError.invalidBounds }
        try backend.validate(window)
        let point = CGPoint(x: window.frame.minX + bounds.midX * window.frame.width,
                            y: window.frame.minY + bounds.midY * window.frame.height)
        let matches = try backend.controls(in: window).filter { $0.matches(label, point: point) }
        guard !matches.isEmpty else { throw BackgroundInputError.unsupportedControl }
        guard matches.count == 1 else { throw BackgroundInputError.ambiguousControl }
        let original = matches[0]
        try backend.validate(window)
        let current = try backend.refresh(original, in: window)
        guard current == original, current.matches(label, point: point) else { throw BackgroundInputError.changedControl }
        guard !Task.isCancelled else { throw BackgroundInputError.cancelled }
        let before = backend.desktopState()
        try backend.press(current)
        // Never restore by moving the user's pointer or activating an application.
        // If the target changes desktop state itself, report it and stop.
        guard backend.desktopState() == before else { throw BackgroundInputError.desktopChanged }
    }
}

struct BackgroundControl: Equatable {
    let id: Int
    let title: String
    let detail: String
    let role: String
    let subrole: String
    let frame: CGRect
    let enabled: Bool
    let supportsPress: Bool

    var actionable: Bool {
        supportsPress && enabled && role == kAXButtonRole as String
        && ![kAXCloseButtonSubrole, kAXMinimizeButtonSubrole, kAXFullScreenButtonSubrole, kAXZoomButtonSubrole].contains(subrole)
        && !(title.isEmpty && detail.isEmpty) && frame.width > 0 && frame.height > 0
    }
    func matches(_ label: String, point: CGPoint) -> Bool {
        func normalized(_ s: String) -> String { s.split(whereSeparator: \.isWhitespace).joined(separator: " ").lowercased() }
        return actionable && frame.contains(point) && (normalized(title) == normalized(label) || normalized(detail) == normalized(label))
    }
}

struct BackgroundDesktopState: Equatable {
    let frontmostPID: pid_t?
    let pointer: CGPoint
}

protocol BackgroundAccessibility: AnyObject {
    var trusted: Bool { get }
    func validate(_ window: WizardWindow) throws
    func controls(in window: WizardWindow) throws -> [BackgroundControl]
    func refresh(_ control: BackgroundControl, in window: WizardWindow) throws -> BackgroundControl
    func press(_ control: BackgroundControl) throws
    func desktopState() -> BackgroundDesktopState
}

private final class MacBackgroundAccessibility: BackgroundAccessibility {
    var trusted: Bool { AXIsProcessTrusted() }
    private var elements: [Int: AXUIElement] = [:]
    private var matchedWindow: AXUIElement?

    func validate(_ window: WizardWindow) throws {
        guard WindowVision.isCurrent(window) else { throw BackgroundInputError.staleWindow }
    }

    func controls(in window: WizardWindow) throws -> [BackgroundControl] {
        let root = try accessibilityWindow(window)
        matchedWindow = root
        elements.removeAll()
        var queue = [root]
        var seen: [AXUIElement] = []
        var result: [BackgroundControl] = []
        let deadline = Date().addingTimeInterval(2)
        // Bound traversal; no global/system-wide hit testing and no unrelated apps.
        while !queue.isEmpty {
            guard seen.count < 256, Date() < deadline, !Task.isCancelled else { throw BackgroundInputError.inaccessibleWindow }
            let element = queue.removeFirst()
            if seen.contains(where: { CFEqual($0, element) }) { continue }
            seen.append(element)
            guard samePID(element, window.pid) else { continue }
            if !CFEqual(root, element), let owner = elementValue(element, kAXWindowAttribute), CFEqual(owner, root) {
                let id = seen.count
                if let control = snapshot(element, id: id) {
                    elements[id] = element
                    result.append(control)
                }
            }
            if let children = value(element, kAXChildrenAttribute) as? [AXUIElement] { queue.append(contentsOf: children) }
        }
        return result
    }

    func refresh(_ control: BackgroundControl, in window: WizardWindow) throws -> BackgroundControl {
        guard let element = elements[control.id], let originalWindow = matchedWindow,
              CFEqual(try accessibilityWindow(window), originalWindow), samePID(element, window.pid),
              let owner = elementValue(element, kAXWindowAttribute), CFEqual(owner, originalWindow),
              let current = snapshot(element, id: control.id)
        else { throw BackgroundInputError.changedControl }
        return current
    }

    func press(_ control: BackgroundControl) throws {
        guard let element = elements[control.id] else { throw BackgroundInputError.changedControl }
        let result = AXUIElementPerformAction(element, kAXPressAction as CFString)
        guard result == .success else { throw BackgroundInputError.actionFailed(result.rawValue) }
    }

    func desktopState() -> BackgroundDesktopState {
        .init(frontmostPID: NSWorkspace.shared.frontmostApplication?.processIdentifier, pointer: NSEvent.mouseLocation)
    }

    private func accessibilityWindow(_ target: WizardWindow) throws -> AXUIElement {
        let app = AXUIElementCreateApplication(target.pid)
        AXUIElementSetMessagingTimeout(app, 0.25)
        guard let windows = value(app, kAXWindowsAttribute) as? [AXUIElement] else { throw BackgroundInputError.inaccessibleWindow }
        let matches = windows.filter {
            samePID($0, target.pid) && string($0, kAXTitleAttribute) == target.title && frame($0) == target.frame
        }
        guard !matches.isEmpty else { throw BackgroundInputError.inaccessibleWindow }
        guard matches.count == 1 else { throw BackgroundInputError.ambiguousWindow }
        return matches[0]
    }

    private func snapshot(_ element: AXUIElement, id: Int) -> BackgroundControl? {
        guard let rect = frame(element) else { return nil }
        var actions: CFArray?
        let status = AXUIElementCopyActionNames(element, &actions)
        return .init(id: id, title: string(element, kAXTitleAttribute), detail: string(element, kAXDescriptionAttribute),
                     role: string(element, kAXRoleAttribute), subrole: string(element, kAXSubroleAttribute), frame: rect,
                     enabled: (value(element, kAXEnabledAttribute) as? NSNumber)?.boolValue == true,
                     supportsPress: status == .success && (actions as? [String])?.contains(kAXPressAction as String) == true)
    }

    private func frame(_ element: AXUIElement) -> CGRect? {
        guard let position = value(element, kAXPositionAttribute), CFGetTypeID(position) == AXValueGetTypeID(),
              let size = value(element, kAXSizeAttribute), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
        var point = CGPoint.zero; var dimensions = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &point), AXValueGetValue(size as! AXValue, .cgSize, &dimensions) else { return nil }
        return CGRect(origin: point, size: dimensions)
    }
    private func value(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
        var result: CFTypeRef?
        return AXUIElementCopyAttributeValue(element, name as CFString, &result) == .success ? result : nil
    }
    private func string(_ element: AXUIElement, _ name: String) -> String { value(element, name) as? String ?? "" }
    private func elementValue(_ element: AXUIElement, _ name: String) -> AXUIElement? {
        guard let result = value(element, name), CFGetTypeID(result) == AXUIElementGetTypeID() else { return nil }
        return (result as! AXUIElement)
    }
    private func samePID(_ element: AXUIElement, _ pid: pid_t) -> Bool {
        var actual: pid_t = 0
        return AXUIElementGetPid(element, &actual) == .success && actual == pid
    }
}
