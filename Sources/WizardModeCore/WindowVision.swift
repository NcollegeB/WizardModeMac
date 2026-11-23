import AppKit
import CoreGraphics
import CoreImage
import Darwin
import Foundation
import ScreenCaptureKit
import Security
import Vision

public struct WizardWindow: Equatable, Sendable {
    public let id: CGWindowID
    public let pid: pid_t
    public let bundleID: String
    public let title: String
    public let frame: CGRect
    public let isOnScreen: Bool
}

public struct WizardTextLine: Equatable {
    public let text: String
    public let confidence: Float
    /// Fractional bounds in the window image, with origin at its upper-left.
    public let bounds: CGRect

    public init(text: String, confidence: Float, bounds: CGRect) {
        self.text = text
        self.confidence = confidence
        self.bounds = bounds
    }
}

public struct WizardCardObservation: Equatable {
    public let name: String
    public let bounds: CGRect
    /// Appearance of a recognized hand card. Dimmed or indeterminate cards are never candidates.
    public let isPlayable: Bool?

    public init(name: String, bounds: CGRect, isPlayable: Bool?) {
        self.name = name
        self.bounds = bounds
        self.isPlayable = isPlayable
    }
}

/// One visually dominant attack or adjacent, equally dominant cards with the same name.
public struct WizardCardFocus: Equatable {
    public let name: String
    public let candidateBounds: [CGRect]
    public let isPlayable: Bool

    public init(name: String, candidateBounds: [CGRect], isPlayable: Bool) {
        self.name = name
        self.candidateBounds = candidateBounds
        self.isPlayable = isPlayable
    }
}

public struct WizardFrame {
    public let window: WizardWindow
    public let capturedAt: Date
    public let pixelWidth: Int
    public let pixelHeight: Int
    public let lines: [WizardTextLine]
    public let cards: [WizardCardObservation]
    /// Upper-left combat HUD labels paired with their visible remaining/maximum health.
    public let enemyNameplates: [WizardTextLine]
    public let targetMode: WizardTargetMode?
    public let questArrow: QuestArrowObservation?
    public let focusedCard: WizardCardFocus?
    public let approachSight: VisibleApproachSight?

    public init(window: WizardWindow, capturedAt: Date, pixelWidth: Int, pixelHeight: Int,
                lines: [WizardTextLine], cards: [WizardCardObservation] = [], questArrow: QuestArrowObservation? = nil,
                focusedCard: WizardCardFocus? = nil, approachSight: VisibleApproachSight? = nil) {
        self.window = window
        self.capturedAt = capturedAt
        self.pixelWidth = pixelWidth
        self.pixelHeight = pixelHeight
        self.lines = lines
        self.cards = cards
        self.enemyNameplates = WindowVision.enemyNameplates(in: lines)
        self.targetMode = WindowVision.targetMode(in: lines)
        self.questArrow = questArrow
        self.focusedCard = focusedCard
        self.approachSight = approachSight
    }
}

public enum WizardPanel: String { case backpack }

public struct WizardPanelEvidence {
    public let panel: WizardPanel
    public let windowID: CGWindowID
    public let capturedAt: Date
    public let title: WizardTextLine
    public let supportingBounds: CGRect
}

/// A change in the visible planning UI; only the game log can confirm submission.
public enum WizardBattleChange: Equatable {
    case targetPrompt, enlargedCard, changedHand, unchanged, indeterminate
}

public enum WindowVisionError: LocalizedError {
    case screenRecording, staleWindow, unavailable, unreadable

    public var errorDescription: String? {
        switch self {
        case .screenRecording: return "Screen Recording permission is required to read the Wizard101 window."
        case .staleWindow: return "The verified Wizard101 window changed."
        case .unavailable: return "The game window is unavailable or its image geometry changed."
        case .unreadable: return "No supported in-game HUD was visible."
        }
    }
}

public enum WindowVision {
    static let officialBundleID = "com.kingsisle.wizard101"
    private static let allowedExecutables = ["Wizard101", "wine64-preloader", "wine-preloader", "wineloader64", "wineloader"]

    /// Includes an occluded game, but excludes minimized windows and launch/login screens.
    public static func discover() async throws -> [WizardWindow] {
        let available = try await shareableWindows()
        var games: [WizardWindow] = []
        for candidate in available {
            guard let target = descriptor(candidate) else { continue }
            let image = try await capture(candidate, target: target)
            if hasInGameHUD(try gameplayText(image), image: image), isCurrent(target) { games.append(target) }
        }
        return games
    }

    public static func observe(_ window: WizardWindow) async throws -> WizardFrame {
        let (capturedAt, image) = try await reobserveImage(window)
        let result = try analyze(image)
        guard hasInGameHUD(result.lines, image: image) else { throw WindowVisionError.unreadable }
        guard isCurrent(window) else { throw WindowVisionError.staleWindow }
        let arrow = result.cards.isEmpty && rail(result.lines) == nil
            ? QuestArrowVision.observe(image: image, windowID: window.id, capturedAt: capturedAt, lines: result.lines)
            : nil
        let sight = arrow.flatMap { VisibleApproach.sight(image: image, window: window, at: capturedAt,
                                                         lines: result.lines, arrow: $0) }
        return .init(window: window, capturedAt: capturedAt, pixelWidth: image.width, pixelHeight: image.height,
                     lines: result.lines, cards: result.cards, questArrow: arrow, focusedCard: result.focusedCard,
                     approachSight: sight)
    }

    /// Reads a panel in an already verified game window, even when that panel covers the HUD.
    public static func observePanel(_ panel: WizardPanel, in window: WizardWindow) async throws -> WizardPanelEvidence? {
        let (capturedAt, image) = try await reobserveImage(window)
        let evidence = try panelEvidence(panel, image: image, windowID: window.id, capturedAt: capturedAt)
        guard isCurrent(window) else { throw WindowVisionError.staleWindow }
        return evidence
    }

    private static func reobserveImage(_ window: WizardWindow) async throws -> (Date, CGImage) {
        guard isCurrent(window) else { throw WindowVisionError.staleWindow }
        let windows = try await shareableWindows()
        guard let source = windows.first(where: { $0.windowID == window.id }),
              descriptor(source) == window else { throw WindowVisionError.staleWindow }
        let capturedAt = Date()
        return (capturedAt, try await capture(source, target: window))
    }

    // Mappings are restricted to the eight uppercase glyphs of the BACKPACK title.
    // They are never applied to user text, spell titles, or member names.
    static func isBackpackTitle(_ string: String) -> Bool {
        let lookalikes: [Character: Character] = ["В":"B", "А":"A", "С":"C", "К":"K", "Р":"P",
                                                  "Β":"B", "Α":"A", "Κ":"K", "Ρ":"P"]
        return String(string.uppercased().filter { !$0.isWhitespace }.map { lookalikes[$0] ?? $0 }) == "BACKPACK"
    }

    static func backpackTitle(_ line: WizardTextLine) -> Bool {
        line.confidence >= 0.85 && (0.41...0.59).contains(line.bounds.midX) &&
            (0.06...0.25).contains(line.bounds.midY) && isBackpackTitle(line.text)
    }

    public static func panelEvidence(_ panel: WizardPanel, image: CGImage,
                                     windowID: CGWindowID, capturedAt: Date) throws -> WizardPanelEvidence? {
        let lines = try recognize(image)
        guard let (title, count) = try inventoryTitle(image, lines: lines) else { return nil }
        return WizardPanelEvidence(panel: panel, windowID: windowID, capturedAt: capturedAt, title: title, supportingBounds: count)
    }

    private static func gameplayText(_ image: CGImage) throws -> [WizardTextLine] {
        var lines = try recognize(image)
        if lines.contains(where: backpackTitle) { return lines }
        if let (title, _) = try inventoryTitle(image, lines: lines) { return lines + [title] }
        guard !hasOverlay(lines), rail(lines) == nil, !lines.contains(where: trackedObjective) else { return lines }
        // Chat can overlap the right end of the objective strip. Read only intact
        // words. Crops touching the text edge cannot supply a complete objective.
        for rightEdge in [0.76, 0.514] {
            let size = CGSize(width: image.width, height: image.height)
            let region = CGRect(x: 0.24 * size.width, y: 0.875 * size.height,
                                width: (rightEdge - 0.24) * size.width, height: 0.085 * size.height).integral
            guard let crop = image.cropping(to: region) else { continue }
            for line in try recognize(crop) where line.confidence >= 0.85 && line.bounds.minX > 0.015 && line.bounds.maxX < 0.985 {
                let b = line.bounds
                let candidate = WizardTextLine(text: line.text, confidence: line.confidence,
                    bounds: CGRect(x: (region.minX + b.minX * region.width) / size.width,
                                   y: (region.minY + b.minY * region.height) / size.height,
                                   width: b.width * region.width / size.width, height: b.height * region.height / size.height))
                if trackedObjective(candidate) { lines.append(candidate); return lines }
            }
        }
        return lines
    }

    private static func inventoryTitle(_ image: CGImage, lines: [WizardTextLine]) throws -> (WizardTextLine, CGRect)? {
        // A field label on a login screen can never establish an inventory panel.
        guard !lines.contains(where: { ["password", "username", "log in"].contains($0.text.lowercased()) }) else { return nil }
        let counts = lines.filter { line in
            guard line.confidence >= 0.85, (0.27...0.45).contains(line.bounds.midX),
                  (0.70...0.90).contains(line.bounds.midY) else { return false }
            let pieces = line.text.split(separator: "/", omittingEmptySubsequences: false)
            guard pieces.count == 2, let used = Int(pieces[0].trimmingCharacters(in: .whitespaces)),
                  let total = Int(pieces[1].trimmingCharacters(in: .whitespaces)) else { return false }
            return used >= 0 && total > 0 && total <= 9999 && used <= total
        }
        guard counts.count == 1, let count = counts.first else { return nil }
        var titles = lines.filter(backpackTitle)
        if titles.isEmpty {
            // Isolate and enlarge the parchment title; increase local contrast
            // independently of the original OCR pass for decorative fonts.
            let box = CGRect(x: CGFloat(image.width) * 0.39, y: CGFloat(image.height) * 0.065,
                             width: CGFloat(image.width) * 0.22, height: CGFloat(image.height) * 0.16).integral
            if let crop = image.cropping(to: box), let large = upscale(crop) {
                let contrast = CIImage(cgImage: large).applyingFilter("CIColorControls",
                    parameters: [kCIInputContrastKey: 1.45, kCIInputSaturationKey: 0])
                if let enhanced = CIContext().createCGImage(contrast, from: contrast.extent) {
                    titles = try recognize(enhanced).map { local in
                        let b = local.bounds, w = CGFloat(image.width), h = CGFloat(image.height)
                        return WizardTextLine(text: local.text, confidence: local.confidence,
                            bounds: CGRect(x: (box.minX + b.minX * box.width) / w, y: (box.minY + b.minY * box.height) / h,
                                           width: b.width * box.width / w, height: b.height * box.height / h))
                    }.filter(backpackTitle)
                }
            }
        }
        guard titles.count == 1, let title = titles.first else { return nil }
        return (.init(text: "Backpack", confidence: title.confidence, bounds: title.bounds), count.bounds)
    }

    /// Recheck the actual owner executable, signed outer bundle, and current window metadata.
    public static func isCurrent(_ window: WizardWindow) -> Bool {
        guard window.bundleID == officialBundleID, window.isOnScreen,
              let info = CGWindowListCopyWindowInfo(.optionIncludingWindow, window.id)
                as? [[String: Any]],
              let row = info.first,
              (row[kCGWindowNumber as String] as? NSNumber)?.uint32Value == window.id,
              (row[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value == window.pid,
              (row[kCGWindowLayer as String] as? NSNumber)?.intValue == 0,
              row[kCGWindowIsOnscreen as String] as? Bool == true,
              let title = row[kCGWindowName as String] as? String, title == window.title,
              allowedTitle(title), let bounds = row[kCGWindowBounds as String] as? NSDictionary,
              let rect = CGRect(dictionaryRepresentation: bounds), rect == window.frame else { return false }
        return verifiedOwner(window.pid)
    }

    private static func shareableWindows() async throws -> [SCWindow] {
        guard CGPreflightScreenCaptureAccess() else { throw WindowVisionError.screenRecording }
        return try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false).windows
    }

    static func allowedTitle(_ title: String) -> Bool {
        ["wizard101", "wizard101 game client"].contains(title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
    }

    static func descriptor(_ candidate: SCWindow) -> WizardWindow? {
        guard candidate.windowLayer == 0, candidate.isOnScreen, let title = candidate.title,
              allowedTitle(title), candidate.frame.width >= 400, candidate.frame.height >= 260,
              let owner = candidate.owningApplication, verifiedOwner(owner.processID) else { return nil }
        return WizardWindow(id: candidate.windowID, pid: owner.processID, bundleID: officialBundleID,
                            title: title, frame: candidate.frame, isOnScreen: true)
    }

    static func allowedExecutable(_ executable: URL, in bundle: URL) -> Bool {
        if executable == bundle.appendingPathComponent("Contents/MacOS/Wizard101") { return true }
        let runtime = bundle.appendingPathComponent("Contents/SharedSupport/wizard101/Wizard101", isDirectory: true)
        return allowedExecutables.dropFirst().contains { executable == runtime.appendingPathComponent($0) }
    }

    private static func verifiedOwner(_ pid: pid_t) -> Bool {
        var bytes = [CChar](repeating: 0, count: 4 * Int(MAXPATHLEN))
        guard proc_pidpath(pid, &bytes, UInt32(bytes.count)) > 0 else { return false }
        let executable = URL(fileURLWithPath: String(cString: bytes)).resolvingSymlinksInPath()
        var name = [CChar](repeating: 0, count: 128)
        guard proc_name(pid, &name, UInt32(name.count)) > 0 else { return false }
        let processName = String(cString: name)
        guard ["Wizard101", "WizardGraphicalClient.exe"].contains(processName),
              let installed = NSWorkspace.shared.urlForApplication(withBundleIdentifier: officialBundleID),
              Bundle(url: installed)?.bundleIdentifier == officialBundleID else { return false }
        let bundle = installed.resolvingSymlinksInPath()
        if processName == "Wizard101" {
            guard executable.path == bundle.appendingPathComponent("Contents/MacOS/Wizard101").path else { return false }
        } else {
            // Wine hard-links its signed preloader into a temporary directory. The
            // kernel can return any link name for that vnode. Match device and inode.
            let runtime = bundle.appendingPathComponent("Contents/SharedSupport/wizard101/Wizard101", isDirectory: true)
            guard let officialLoader = allowedExecutables.dropFirst().map({ runtime.appendingPathComponent($0) })
                .first(where: { sameRegularFile(executable, $0) }),
                  allowedExecutable(officialLoader, in: bundle),
                  signed(officialLoader, rule: #"anchor apple generic and certificate leaf[subject.OU] = "2C6PJVJ4XC""#)
            else { return false }
        }
        return signed(bundle, rule: #"anchor apple generic and identifier "com.kingsisle.wizard101" and certificate leaf[subject.OU] = "2C6PJVJ4XC""#)
    }

    static func sameRegularFile(_ lhs: URL, _ rhs: URL) -> Bool {
        var a = stat(), b = stat()
        guard stat(lhs.path, &a) == 0, stat(rhs.path, &b) == 0,
              (a.st_mode & S_IFMT) == S_IFREG, (b.st_mode & S_IFMT) == S_IFREG else { return false }
        return a.st_dev == b.st_dev && a.st_ino == b.st_ino
    }

    private static func signed(_ url: URL, rule: String) -> Bool {
        var code: SecStaticCode?
        var requirement: SecRequirement?
        guard SecStaticCodeCreateWithPath(url as CFURL, [], &code) == errSecSuccess, let code,
              SecRequirementCreateWithString(rule as CFString, [], &requirement) == errSecSuccess,
              let requirement else { return false }
        return SecStaticCodeCheckValidity(code, SecCSFlags(rawValue: kSecCSDoNotValidateResources),
                                          requirement) == errSecSuccess
    }

    private static func capture(_ source: SCWindow, target: WizardWindow) async throws -> CGImage {
        let filter = SCContentFilter(desktopIndependentWindow: source)
        let size = filter.contentRect.size
        guard abs(size.width - target.frame.width) <= 1, abs(size.height - target.frame.height) <= 1,
              size.width > 0, size.height > 0, filter.pointPixelScale > 0 else { throw WindowVisionError.unavailable }
        let config = SCStreamConfiguration()
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        config.ignoreGlobalClipSingleWindow = true
        config.width = Int((size.width * CGFloat(filter.pointPixelScale)).rounded())
        config.height = Int((size.height * CGFloat(filter.pointPixelScale)).rounded())
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        guard image.width == config.width, image.height == config.height else { throw WindowVisionError.unavailable }
        return image
    }

    public static func recognize(_ image: CGImage) throws -> [WizardTextLine] {
        try read(image, header: false)
    }

    static func upperLeft(_ box: CGRect) -> CGRect {
        CGRect(x: box.minX, y: 1 - box.maxY, width: box.width, height: box.height)
    }

    private static func read(_ image: CGImage, header: Bool) throws -> [WizardTextLine] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        request.usesLanguageCorrection = header
        request.minimumTextHeight = header ? 0.012 : 0.006
        if header { request.customWords = names }
        try VNImageRequestHandler(cgImage: image).perform([request])
        return (request.results ?? []).compactMap { result in
            let candidates = result.topCandidates(header ? 4 : 1)
            let recognized = header ? candidates.filter { knownTitle($0.string) != nil } : candidates
            guard let candidate = recognized.first,
                  !header || Set(recognized.compactMap { knownTitle($0.string) }).count == 1 else { return nil }
            return .init(text: candidate.string, confidence: candidate.confidence, bounds: upperLeft(result.boundingBox))
        }
    }

    private static let names = ["Frost Beetle", "Scarab", "Thunder Snake", "Fire Cat", "Blood Bat", "Imp", "Dark Sprite"]
    private static func letters(_ s: String) -> String { s.lowercased().filter(\.isLetter) }

    static func knownTitle(_ text: String) -> String? {
        let key = letters(text)
        if ["thundershake", "thundersmake"].contains(key) { return "Thunder Snake" }
        return names.first { letters($0) == key }
    }

    static func enemyNameplates(in lines: [WizardTextLine]) -> [WizardTextLine] {
        enemyPlatePairs(in: lines).map(\.name)
    }

    public static func uniqueEnemyHealth(named name: String, in lines: [WizardTextLine]) -> WizardTextLine? {
        let pairs = enemyPlatePairs(in: lines).filter { $0.name.text.caseInsensitiveCompare(name) == .orderedSame }
        return pairs.count == 1 ? pairs.first?.health : nil
    }

    private static func enemyPlatePairs(in lines: [WizardTextLine]) -> [(name: WizardTextLine, health: WizardTextLine)] {
        // The game draws the same name over actors in the scene. Only the HUD list
        // puts the label immediately above its left-aligned remaining/max health.
        let region = lines.filter {
            $0.confidence >= 0.85 && $0.bounds.minX >= 0.025 && $0.bounds.minX <= 0.20 &&
                $0.bounds.minY >= 0 && $0.bounds.maxY <= 0.21 && (0.007...0.05).contains($0.bounds.height)
        }
        let healthRows = region.filter { row in
            let fields = row.text.split(separator: "/", omittingEmptySubsequences: false)
            guard fields.count == 2 else { return false }
            let numbers = fields.map { $0.trimmingCharacters(in: .whitespaces) }
            guard numbers.allSatisfy({ !$0.isEmpty && $0.count <= 8 && $0.allSatisfy(\.isNumber) }),
                  let remaining = Int(numbers[0]), let maximum = Int(numbers[1]) else { return false }
            return remaining > 0 && remaining <= maximum
        }
        let names = region.filter { $0.text.filter(\.isLetter).count >= 2 && !$0.text.contains("/") }
        func aligned(_ name: WizardTextLine, _ row: WizardTextLine) -> Bool {
            let gap = row.bounds.minY - name.bounds.maxY
            return abs(row.bounds.minX - name.bounds.minX) <= 0.009 &&
                gap >= -name.bounds.height * 0.25 && gap <= name.bounds.height * 0.70
        }
        return names.compactMap { name in
            let paired = healthRows.filter { aligned(name, $0) }
            guard paired.count == 1, let row = paired.first,
                  names.filter({ aligned($0, row) }).count == 1 else { return nil }
            return (name, row)
        }
    }

    static func hasOverlay(_ lines: [WizardTextLine]) -> Bool {
        let terms = ["log in", "login", "password", "select a wizard", "character selection", "buy now",
                     "buy crowns", "purchase", "crown shop", "crownshop", "quit game", "game options",
                     "backpack", "spell deck", "redeem code", "shopping cart"]
        return lines.contains { line in
            if backpackTitle(line) { return true }
            let label = line.text.lowercased()
            return line.bounds.midX > 0.10 && line.bounds.midX < 0.9 && terms.contains { label.contains($0) }
        }
    }

    /// The installed English GUI locale labels individual and team targeting separately.
    /// The prompt establishes eligibility; it does not identify the keyboard-focused enemy.
    public static func targetMode(in lines: [WizardTextLine]) -> WizardTargetMode? {
        let relevant = lines.filter {
            $0.confidence >= 0.78 && (0.15...0.85).contains($0.bounds.midX) &&
                (0.20...0.78).contains($0.bounds.midY)
        }
        func words(_ line: WizardTextLine) -> String {
            line.text.lowercased().split(whereSeparator: { !$0.isLetter }).joined(separator: " ")
        }
        func role(_ text: String) -> WizardTargetMode? {
            // The leading mouse icon can become a single OCR letter. Arbitrary
            // sentence prefixes, e.g. chat or tooltips quoting this text, are ambiguous.
            var fields = text.split(separator: " ")
            if fields.count == 6 && fields.first?.count == 1 { fields.removeFirst() }
            let phrase = fields.joined(separator: " ")
            if phrase == "highlighted players to select target" { return .players }
            if phrase == "highlighted team to select target" { return .team }
            if ["select a target", "choose a target", "select target", "choose target", "select an enemy", "choose an enemy"].contains(text) { return .generic }
            return nil
        }
        var modes = Set(relevant.compactMap { role(words($0)) })
        for start in relevant where words(start).contains("highlighted") {
            let options = relevant.filter { end in
                guard end.bounds.minX >= start.bounds.maxX - 0.008, end.bounds.minX - start.bounds.maxX <= 0.035,
                      abs(start.bounds.midY - end.bounds.midY) <= max(start.bounds.height,end.bounds.height) * 0.55 else { return false }
                return role(words(start) + " " + words(end)) != nil
            }
            if options.count == 1, let end = options.first, let r = role(words(start) + " " + words(end)) { modes.insert(r) }
        }
        if modes.contains(.players) || modes.contains(.team) { modes.remove(.generic) }
        return modes.count == 1 ? modes.first : nil
    }

    /// Compares two observations of one planning turn. The caller must independently
    /// confirm the same local duel and round in the ordinary game log.
    public static func battleChange(before: WizardFrame, after: WizardFrame, card name: String) -> WizardBattleChange {
        let elapsed = after.capturedAt.timeIntervalSince(before.capturedAt)
        guard before.window == after.window, before.pixelWidth == after.pixelWidth,
              before.pixelHeight == after.pixelHeight, (0...5).contains(elapsed),
              !hasOverlay(before.lines), !hasOverlay(after.lines),
              !before.enemyNameplates.isEmpty, !after.enemyNameplates.isEmpty,
              let name = knownTitle(name) else { return .indeterminate }
        let matches = before.cards.filter { $0.name == name && $0.isPlayable == true }
        guard matches.count == 1, let card = matches.first else { return .indeterminate }
        if before.targetMode == nil, after.targetMode != nil {
            return .targetPrompt
        }
        let names = before.cards.map(\.name), newNames = after.cards.map(\.name)
        if names.count >= 3 && newNames.count == names.count && !newNames.contains(name) {
            let changed = zip(names, newNames).filter { $0 != $1 }
            if changed.count == 1, changed[0].0 == name, !names.contains(changed[0].1) { return .changedHand }
        }
        // The enlarged title can extend outside the normal slot so full-window
        // OCR, independent of fixed-slot card recognition, supplies this evidence.
        let oldHeaders = before.lines.filter {
            knownTitle($0.text) == name && $0.confidence >= 0.85 && card.bounds.contains(CGPoint(x: $0.bounds.midX, y: $0.bounds.midY))
        }
        if oldHeaders.count == 1, let old = oldHeaders.first {
            let large = after.lines.filter { line in
                let b = line.bounds
                return knownTitle(line.text) == name && line.confidence >= 0.85 &&
                    abs(b.midX - card.bounds.midX) < card.bounds.width * 0.65 &&
                    b.midY < old.bounds.midY - old.bounds.height && b.midY > card.bounds.minY - card.bounds.height &&
                    b.height >= old.bounds.height * 1.35 && b.width >= old.bounds.width * 1.30
            }
            if large.count == 1 { return .enlargedCard }
        }
        if names == newNames && rail(after.lines) != nil { return .unchanged }
        return .indeterminate
    }

    private static func trackedObjective(_ line: WizardTextLine) -> Bool {
        guard line.bounds.midY > 0.70, line.bounds.midX > 0.20, line.bounds.midX < 0.80 else { return false }
        let text = line.text.lowercased()
        return ["talk to ", "defeat ", "collect ", "go to ", "explore ", "find ", "use "].contains { text.hasPrefix($0) }
    }

    static func hasInGameHUD(_ lines: [WizardTextLine], image: CGImage) -> Bool {
        if hasInGameHUD(lines) { return true }
        guard !hasOverlay(lines), lines.contains(where: {
            $0.text.lowercased() == "shop" && $0.confidence >= 0.85 && $0.bounds.maxX < 0.12 && $0.bounds.maxY < 0.16
        }) else { return false }
        let counters = lines.filter { $0.confidence >= 0.85 && !$0.text.isEmpty && $0.text.allSatisfy(\.isNumber) }
        let health = counters.filter { (0.017...0.073).contains($0.bounds.midX) && (0.79...0.93).contains($0.bounds.midY) }
        let mana = counters.filter { (0.065...0.135).contains($0.bounds.midX) && (0.845...0.97).contains($0.bounds.midY) }
        guard health.count == 1, mana.count == 1, let red = health.first, let blue = mana.first,
              blue.bounds.midX > red.bounds.midX, blue.bounds.midY > red.bounds.midY else { return false }
        return coloredOrb(image, around: red.bounds, red: true) && coloredOrb(image, around: blue.bounds, red: false)
    }

    private static func coloredOrb(_ image: CGImage, around bounds: CGRect, red: Bool) -> Bool {
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let region = CGRect(x: (bounds.midX - bounds.width * 0.85) * w, y: (bounds.midY - bounds.height * 0.90) * h,
                            width: bounds.width * 1.7 * w, height: bounds.height * 1.8 * h).integral
        guard let crop = image.cropping(to: region) else { return false }
        let side = 20
        var samples = [UInt8](repeating: 0, count: side * side * 4)
        guard samples.withUnsafeMutableBytes({ bytes -> Bool in
            guard let context = CGContext(data: bytes.baseAddress, width: side, height: side, bitsPerComponent: 8,
                bytesPerRow: 4 * side, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGBitmapInfo.byteOrder32Big.rawValue |
                    CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            context.draw(crop, in: CGRect(x: 0, y: 0, width: side, height: side)); return true
        }) else { return false }
        var count = 0
        for i in stride(from: 0, to: samples.count, by: 4) {
            let r = Int(samples[i]), g = Int(samples[i + 1]), b = Int(samples[i + 2])
            let primary = red ? r : b, secondary = red ? b : r
            if primary >= 65 && primary > g + 28 && primary > secondary + 22 { count += 1 }
        }
        return count >= side * side / 6
    }

    static func hasInGameHUD(_ lines: [WizardTextLine]) -> Bool {
        guard !hasOverlay(lines) else { return false }
        if rail(lines) != nil { return true }
        if rail(lines, allowOccludedDraw: true) != nil && !enemyNameplates(in: lines).isEmpty &&
            lines.contains(where: { knownTitle($0.text) != nil && (0.30...0.47).contains($0.bounds.midY) && $0.bounds.height >= 0.014 }) { return true }
        if targetMode(in: lines) != nil && !enemyNameplates(in: lines).isEmpty { return true }
        let hp = lines.contains { $0.bounds.midX < 0.17 && $0.bounds.midY > 0.82 &&
            $0.text.count >= 2 && $0.text.allSatisfy(\.isNumber) }
        let bottomHUD = lines.contains { line in
            guard line.bounds.midY > 0.62 && line.bounds.midX > 0.20 && line.bounds.midX < 0.80 else { return false }
            let text = line.text.lowercased()
            return ["talk to ", "defeat ", "collect ", "go to ", "explore ", "find ", "use ",
                    "continue", "next", "done"].contains { text.hasPrefix($0) }
        }
        return hp && bottomHUD
    }

    private static func rail(_ lines: [WizardTextLine], allowOccludedDraw: Bool = false) -> (pass: CGPoint, draw: CGPoint)? {
        func point(_ name: String) -> CGPoint? {
            let matches = lines.filter { $0.confidence >= 0.6 && letters($0.text) == name &&
                (0.45...0.78).contains($0.bounds.midY) }
            guard matches.count == 1, let b = matches.first?.bounds else { return nil }
            return CGPoint(x: b.midX, y: b.midY)
        }
        guard let pass = point("pass"), let flee = point("flee") else { return nil }
        let draw: CGPoint
        if let visible = point("draw") { draw = visible }
        else if allowOccludedDraw { draw = CGPoint(x: (pass.x + flee.x) * 0.5, y: (pass.y + flee.y) * 0.5) }
        else { return nil }
        let gap = draw.x - pass.x
        guard (0.085...0.26).contains(gap), abs((flee.x - draw.x) / gap - 1) < 0.16,
              abs(pass.y - draw.y) < 0.025, abs(pass.y - flee.y) < 0.025 else { return nil }
        return (pass, draw)
    }

    /// OCR and visual evidence from an isolated window image. No image leaves this process.
    public static func analyze(_ image: CGImage) throws -> (lines: [WizardTextLine], cards: [WizardCardObservation], focusedCard: WizardCardFocus?) {
        var lines = try gameplayText(image)
        guard !hasOverlay(lines), let anchors = rail(lines, allowOccludedDraw: true), let raster = RGBRaster(image) else { return (lines, [], nil) }
        let focus = enlargedFocus(lines, raster: raster, gap: anchors.draw.x - anchors.pass.x, center: anchors.draw.x)
        if let focus {
            return (lines, focus.candidateBounds.map { .init(name: focus.name, bounds: $0, isPlayable: focus.isPlayable) }, focus)
        }
        guard let rail = rail(lines) else { return (lines, [], nil) }
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let d = (rail.draw.x - rail.pass.x) * w
        let cardSize = CGSize(width: 0.31 * d, height: 0.476 * d)
        let top = rail.pass.y * h - 0.71 * d
        func slots(offset: CGFloat) -> [CGRect] {
            (-4...4).compactMap { index in
                let center = rail.draw.x * w + (CGFloat(index) + offset) * 0.354 * d
                let rect = CGRect(x: center - cardSize.width / 2, y: top,
                                  width: cardSize.width, height: cardSize.height)
                guard rect.minX >= 0, rect.maxX <= w, rect.minY >= 0, rect.maxY <= h,
                      raster.isCard(rect, unit: d) else { return nil }
                return rect
            }
        }
        let a = slots(offset: 0), b = slots(offset: 0.5)
        guard a.count != b.count else { return (lines, [], nil) }
        let candidates = a.count > b.count ? a : b
        var cards: [WizardCardObservation] = []
        for card in candidates {
            try Task.checkCancellation()
            let wide = CGRect(x: card.minX - 0.045 * card.width, y: card.minY - 0.008 * card.height,
                              width: 1.10 * card.width, height: 0.18 * card.height).integral
            // A narrow second pass isolates short, centered titles from the pip and school icons.
            let centered = CGRect(x: card.minX + 0.28 * card.width, y: card.minY + 0.025 * card.height,
                                  width: 0.44 * card.width, height: 0.15 * card.height).integral
            var candidate: WizardTextLine?
            for header in [wide, centered] {
                guard let crop = image.cropping(to: header), let enlarged = upscale(crop) else { continue }
                let found = try read(enlarged, header: true)
                guard found.count == 1, let observation = found.first, observation.confidence >= 0.55,
                      let title = knownTitle(observation.text) else { continue }
                let box = observation.bounds
                let unitBox = CGRect(x: (header.minX + box.minX * header.width) / w,
                                     y: (header.minY + box.minY * header.height) / h,
                                     width: box.width * header.width / w, height: box.height * header.height / h)
                candidate = .init(text: title, confidence: observation.confidence, bounds: unitBox)
                break
            }
            guard let nameLine = candidate else { continue }
            let title = nameLine.text
            let bounds = CGRect(x: card.minX / w, y: card.minY / h, width: card.width / w, height: card.height / h)
            cards.append(.init(name: title, bounds: bounds, isPlayable: raster.appearance(card)))
            lines.removeAll { line in
                abs(line.bounds.midX - nameLine.bounds.midX) < bounds.width * 0.38 &&
                    abs(line.bounds.midY - nameLine.bounds.midY) < bounds.height * 0.06
            }
            lines.append(nameLine)
        }
        return (lines, cards, nil)
    }

    private static func enlargedFocus(_ lines: [WizardTextLine], raster: RGBRaster, gap: CGFloat, center: CGFloat) -> WizardCardFocus? {
        guard !enemyNameplates(in: lines).isEmpty else { return nil }
        let w = CGFloat(raster.width), h = CGFloat(raster.height), unit = gap * w
        // Verify an enlarged card's header, two contrasting sides, and vivid
        // portrait independently. This also rejects the normal-sized fan.
        let headers = lines.filter {
            $0.confidence >= 0.85 && (0.26...0.75).contains($0.bounds.midX) &&
                (0.28...0.475).contains($0.bounds.midY) && (0.056...0.11).contains($0.bounds.height * h / unit) &&
                $0.text.filter(\.isLetter).count >= 2
        }
        var cards: [(String?, CGRect, Int, Bool)] = []
        for header in headers {
            var best: (CGRect, Int)?
            for scale in [0.52, 0.55, 0.58, 0.61, 0.64, 0.67, 0.70] as [CGFloat] {
                let width = scale * unit, height = width * 1.53
                let rect = CGRect(x: header.bounds.midX * w - width / 2,
                                  y: header.bounds.minY * h - 0.042 * height, width: width, height: height)
                guard rect.minX >= 0, rect.maxX < w, rect.minY > 0, rect.maxY < h else { continue }
                let strength = raster.edgeStrength(rect, unit: unit)
                if strength >= 58, strength > (best?.1 ?? 0) { best = (rect, strength) }
            }
            if let (rect, score) = best {
                cards.append((knownTitle(header.text), rect, score, raster.appearance(rect) == true))
            }
        }
        guard !cards.isEmpty, cards.count <= 2,
              let name = cards[0].0, cards.allSatisfy({ $0.0 == name && $0.3 }) else { return nil }
        cards.sort { $0.1.midX < $1.1.midX }
        if cards.count == 1 {
            // The keyboard lens is centered above Draw. If a neighbor's title
            // failed OCR, the surviving half of a two-card lens is off-center.
            guard abs(cards[0].1.midX - center * w) < cards[0].1.width * 0.30 else { return nil }
        } else {
            let left = cards[0].1, right = cards[1].1
            let ratio = right.width / left.width
            guard (0.85...1.18).contains(ratio), abs((left.midX + right.midX) / 2 - center * w) < left.width * 0.22,
                  abs(left.minY - right.minY) < left.height * 0.08,
                  abs(right.minX - left.maxX) < left.width * 0.24 else { return nil }
        }
        let bounds = cards.map { _, rect, _, _ in
            CGRect(x: rect.minX / w, y: rect.minY / h, width: rect.width / w, height: rect.height / h)
        }
        return .init(name: name, candidateBounds: bounds, isPlayable: true)
    }

    private static func upscale(_ image: CGImage) -> CGImage? {
        let width = image.width * 3, height = image.height * 3
        guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        context.interpolationQuality = .high
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return context.makeImage()
    }
}

private struct RGBRaster {
    let bytes: [UInt8]
    let width: Int
    let height: Int

    init?(_ image: CGImage) {
        width = image.width
        height = image.height
        guard width > 0, height > 0, width <= 8192, height <= 8192 else { return nil }
        let stride = 4 * width
        var storage = [UInt8](repeating: 0, count: stride * height)
        let w = width, h = height
        let drawn = storage.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(data: buffer.baseAddress, width: w, height: h, bitsPerComponent: 8,
                                          bytesPerRow: stride, space: CGColorSpaceCreateDeviceRGB(),
                                          bitmapInfo: CGBitmapInfo.byteOrder32Big.rawValue |
                                            CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            context.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        guard drawn else { return nil }
        bytes = storage
    }

    private func index(_ x: CGFloat, _ y: CGFloat) -> Int {
        (max(0, min(height - 1, Int(y))) * width + max(0, min(width - 1, Int(x)))) * 4
    }

    func isCard(_ card: CGRect, unit: CGFloat) -> Bool { edgeStrength(card, unit: unit) >= 48 }

    func edgeStrength(_ card: CGRect, unit: CGFloat) -> Int {
        let rows: [CGFloat] = [0.69, 0.76, 0.83, 0.90, 0.94]
        func edge(_ x: CGFloat) -> Int {
            (-4...4).map { shift in
                let mid = x + CGFloat(shift) * 0.0075 * unit
                let sum = rows.reduce(0) { sum, row in
                    let y = card.minY + row * card.height
                    let a = index(mid - 0.0065 * unit, y), b = index(mid + 0.0065 * unit, y)
                    let difference = (0..<3).map { abs(Int(bytes[a + $0]) - Int(bytes[b + $0])) }.max() ?? 0
                    return sum + difference
                }
                return sum / rows.count
            }.max() ?? 0
        }
        return min(edge(card.minX), edge(card.maxX))
    }

    func appearance(_ card: CGRect) -> Bool? {
        var vivid = 0, brightness = 0
        for y in 0..<12 {
            for x in 0..<18 {
                let px = card.minX + (0.16 + (CGFloat(x) + 0.5) / 18 * 0.68) * card.width
                let py = card.minY + (0.21 + (CGFloat(y) + 0.5) / 12 * 0.30) * card.height
                let i = index(px, py)
                let r = Int(bytes[i]), g = Int(bytes[i + 1]), b = Int(bytes[i + 2])
                let hi = max(r, g, b), lo = min(r, g, b)
                brightness += hi
                if hi > 105 && Double(hi - lo) / Double(hi + 1) > 0.28 { vivid += 1 }
            }
        }
        let samples = 18 * 12
        let fraction = Double(vivid) / Double(samples), mean = Double(brightness) / Double(samples)
        if fraction >= 0.44 && mean >= 115 { return true }
        if fraction < 0.055 && mean < 145 { return false }
        return nil
    }
}
