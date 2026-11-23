import AppKit
import CoreGraphics
import Darwin
import Foundation
import ScreenCaptureKit
import Security
import Vision

public struct WizardWindow: Equatable {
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

public struct WizardFrame {
    public let window: WizardWindow
    public let capturedAt: Date
    public let pixelWidth: Int
    public let pixelHeight: Int
    public let lines: [WizardTextLine]
    public let cards: [WizardCardObservation]
    /// Upper-left combat HUD labels paired with their visible remaining/maximum health.
    public let enemyNameplates: [WizardTextLine]

    public init(window: WizardWindow, capturedAt: Date, pixelWidth: Int, pixelHeight: Int,
                lines: [WizardTextLine], cards: [WizardCardObservation] = []) {
        self.window = window
        self.capturedAt = capturedAt
        self.pixelWidth = pixelWidth
        self.pixelHeight = pixelHeight
        self.lines = lines
        self.cards = cards
        self.enemyNameplates = WindowVision.enemyNameplates(in: lines)
    }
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
            if hasInGameHUD(try recognize(image)), isCurrent(target) { games.append(target) }
        }
        return games
    }

    public static func observe(_ window: WizardWindow) async throws -> WizardFrame {
        guard isCurrent(window) else { throw WindowVisionError.staleWindow }
        let windows = try await shareableWindows()
        guard let source = windows.first(where: { $0.windowID == window.id }),
              descriptor(source) == window else { throw WindowVisionError.staleWindow }
        let capturedAt = Date()
        let image = try await capture(source, target: window)
        let result = try analyze(image)
        guard hasInGameHUD(result.lines) else { throw WindowVisionError.unreadable }
        guard isCurrent(window) else { throw WindowVisionError.staleWindow }
        return .init(window: window, capturedAt: capturedAt, pixelWidth: image.width,
                     pixelHeight: image.height, lines: result.lines, cards: result.cards)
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

    private static func descriptor(_ candidate: SCWindow) -> WizardWindow? {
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
        return names.filter { name in
            let paired = healthRows.filter { aligned(name, $0) }
            guard paired.count == 1, let row = paired.first else { return false }
            return names.filter { aligned($0, row) }.count == 1
        }
    }

    static func hasOverlay(_ lines: [WizardTextLine]) -> Bool {
        let terms = ["log in", "login", "password", "select a wizard", "character selection", "buy now",
                     "buy crowns", "purchase", "crown shop", "crownshop", "quit game", "game options",
                     "backpack", "spell deck", "redeem code", "shopping cart"]
        return lines.contains { line in
            let label = line.text.lowercased()
            return line.bounds.midX > 0.10 && line.bounds.midX < 0.9 && terms.contains { label.contains($0) }
        }
    }

    static func hasInGameHUD(_ lines: [WizardTextLine]) -> Bool {
        guard !hasOverlay(lines) else { return false }
        if rail(lines) != nil { return true }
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

    private static func rail(_ lines: [WizardTextLine]) -> (pass: CGPoint, draw: CGPoint)? {
        func point(_ name: String) -> CGPoint? {
            let matches = lines.filter { $0.confidence >= 0.6 && letters($0.text) == name &&
                (0.45...0.78).contains($0.bounds.midY) }
            guard matches.count == 1, let b = matches.first?.bounds else { return nil }
            return CGPoint(x: b.midX, y: b.midY)
        }
        guard let pass = point("pass"), let draw = point("draw"), let flee = point("flee") else { return nil }
        let gap = draw.x - pass.x
        guard (0.085...0.26).contains(gap), abs((flee.x - draw.x) / gap - 1) < 0.16,
              abs(pass.y - draw.y) < 0.025, abs(pass.y - flee.y) < 0.025 else { return nil }
        return (pass, draw)
    }

    /// OCR and visual evidence from an isolated window image. No image leaves this process.
    public static func analyze(_ image: CGImage) throws -> (lines: [WizardTextLine], cards: [WizardCardObservation]) {
        var lines = try recognize(image)
        guard !hasOverlay(lines), let rail = rail(lines), let raster = RGBRaster(image) else { return (lines, []) }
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
        guard a.count != b.count else { return (lines, []) }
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
        return (lines, cards)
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

    func isCard(_ card: CGRect, unit: CGFloat) -> Bool {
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
        return edge(card.minX) >= 48 && edge(card.maxX) >= 48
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
