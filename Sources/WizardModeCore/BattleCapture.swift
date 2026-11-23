// SPDX-License-Identifier: GPL-3.0-only
import AppKit
import CoreGraphics
import Darwin
import Foundation
import ScreenCaptureKit
import Vision

public enum WizardTargetMode: String, Hashable, Sendable { case players, team, generic }

public enum WizardCaptureError: Error, LocalizedError {
    case noGame, multipleGames, invalidSize, busy, timedOut

    public var errorDescription: String? {
        switch self {
        case .noGame: return "The signed Wizard101 game client window is unavailable."
        case .multipleGames: return "More than one signed Wizard101 game window is available."
        case .invalidSize: return "The requested capture width must be between 640 and 2560 pixels."
        case .timedOut: return "ScreenCaptureKit did not return a game frame within two seconds."
        case .busy: return "Another snapshot is already in progress."
        }
    }
}

// ScreenCaptureKit callbacks occasionally stall when the game swaps rendering surfaces.
// Resume the Swift caller once; a late platform reply cannot refresh a stale frame.
private final class CaptureReply<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<T, Error>?
    init(_ continuation: CheckedContinuation<T, Error>) { self.continuation = continuation }
    func finish(_ value: T?, _ error: Error?) {
        lock.lock()
        let item = continuation
        continuation = nil
        lock.unlock()
        guard let item else { return }
        if let error { item.resume(throwing: error) }
        else if let value { item.resume(returning: value) }
        else { item.resume(throwing: WindowVisionError.unavailable) }
    }
}

private func boundedCapture<T>(_ start: (@escaping @Sendable (T?, Error?) -> Void) -> Void) async throws -> T {
    try await withCheckedThrowingContinuation { continuation in
        let reply = CaptureReply(continuation)
        DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + 2) {
            reply.finish(nil, WizardCaptureError.timedOut)
        }
        start { value, error in reply.finish(value, error) }
    }
}

public struct WizardWindowSample {
    public let window: WizardWindow
    public let capturedAt: Date
    public let image: CGImage
}

/// Read-only binding to one signed, visible WizardGraphicalClient window. HUD
/// recognition is intentionally separate so a menu or the loading art can be observed.
public actor WizardCaptureBinding {
    public nonisolated let window: WizardWindow
    private let filter: SCContentFilter
    private let configuration: SCStreamConfiguration
    private var busy = false

    private init(_ window: WizardWindow, filter: SCContentFilter, configuration: SCStreamConfiguration) {
        self.window = window
        self.filter = filter
        self.configuration = configuration
    }

    public static func bind(windowID: CGWindowID? = nil, maxWidth: Int = 1440) async throws -> WizardCaptureBinding {
        guard (640...2560).contains(maxWidth) else { throw WizardCaptureError.invalidSize }
        guard CGPreflightScreenCaptureAccess() else { throw WindowVisionError.screenRecording }
        let content: SCShareableContent = try await boundedCapture { reply in
            SCShareableContent.getExcludingDesktopWindows(true, onScreenWindowsOnly: false, completionHandler: reply)
        }
        let verified = content.windows.compactMap { source -> (SCWindow, WizardWindow)? in
            guard windowID == nil || source.windowID == windowID, let candidate = WindowVision.descriptor(source) else { return nil }
            var name = [CChar](repeating: 0, count: 128)
            guard proc_name(candidate.pid, &name, UInt32(name.count)) > 0,
                  String(cString: name) == "WizardGraphicalClient.exe", WindowVision.isCurrent(candidate) else { return nil }
            return (source, candidate)
        }
        guard verified.count == 1, let (source, window) = verified.first else {
            throw verified.isEmpty ? WizardCaptureError.noGame : WizardCaptureError.multipleGames
        }
        let filter = SCContentFilter(desktopIndependentWindow: source)
        let size = filter.contentRect.size
        guard size.width > 0, size.height > 0, abs(size.width - window.frame.width) <= 1,
              abs(size.height - window.frame.height) <= 1, filter.pointPixelScale > 0 else { throw WindowVisionError.unavailable }
        let scale = min(CGFloat(filter.pointPixelScale), CGFloat(maxWidth) / size.width)
        let config = SCStreamConfiguration()
        config.width = Int((size.width * scale).rounded())
        config.height = Int((size.height * scale).rounded())
        config.showsCursor = false
        config.ignoreShadowsSingleWindow = true
        config.ignoreGlobalClipSingleWindow = true
        return .init(window, filter: filter, configuration: config)
    }

    public func snapshot() async throws -> WizardWindowSample {
        guard !busy else { throw WizardCaptureError.busy }
        busy = true
        defer { busy = false }
        guard WindowVision.isCurrent(window) else { throw WindowVisionError.staleWindow }
        let at = Date()
        let image: CGImage = try await boundedCapture { reply in
            SCScreenshotManager.captureImage(contentFilter: filter, configuration: configuration, completionHandler: reply)
        }
        guard image.width == configuration.width, image.height == configuration.height, WindowVision.isCurrent(window) else {
            throw WindowVisionError.staleWindow
        }
        return .init(window: window, capturedAt: at, image: image)
    }
}

public struct RapidBattleObservation {
    public let targetMode: WizardTargetMode?
    public let enemyNameplates: [WizardTextLine]
    public let visibleEnlargedTitles: [WizardTextLine]
    public let showsCardInstructions: Bool
    fileprivate let healthRows: [String: WizardTextLine]

    public func uniqueEnemyHealth(named name: String) -> WizardTextLine? {
        healthRows[name.lowercased()]
    }
}

public enum RapidBattleReader {
    /// Read only the enemy nameplate and the central instruction/raised-card strip.
    /// No world labels, player/chat text, or raw screenshots are returned.
    public static func read(_ image: CGImage) throws -> RapidBattleObservation {
        let nameLines = try readCrop(image, unit: CGRect(x: 0.035, y: 0.006, width: 0.24, height: 0.18))
        let prompt = try readCrop(image, unit: CGRect(x: 0.18, y: 0.28, width: 0.65, height: 0.39))
        let titles = prompt.compactMap { line -> WizardTextLine? in
            guard line.confidence >= 0.78, (0.285...0.427).contains(line.bounds.midY), line.bounds.height >= 0.014,
                  let name = WindowVision.knownTitle(line.text) else { return nil }
            return .init(text: name, confidence: line.confidence, bounds: line.bounds)
        }
        let plates = WindowVision.enemyNameplates(in: nameLines)
        var health: [String: WizardTextLine] = [:]
        for plate in plates {
            health[plate.text.lowercased()] = WindowVision.uniqueEnemyHealth(named: plate.text, in: nameLines)
        }
        return .init(targetMode: WindowVision.targetMode(in: prompt), enemyNameplates: plates,
                     visibleEnlargedTitles: titles, showsCardInstructions: prompt.contains { $0.text.lowercased().contains("to discard") },
                     healthRows: health)
    }

    private static func readCrop(_ image: CGImage, unit: CGRect) throws -> [WizardTextLine] {
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let rect = CGRect(x: unit.minX * w, y: unit.minY * h, width: unit.width * w, height: unit.height * h).integral
        guard let crop = image.cropping(to: rect) else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        request.recognitionLanguages = ["en-US"]
        request.minimumTextHeight = 0.019
        try VNImageRequestHandler(cgImage: crop).perform([request])
        return (request.results ?? []).compactMap { result in
            guard let candidate = result.topCandidates(1).first else { return nil }
            let b = WindowVision.upperLeft(result.boundingBox)
            return .init(text: candidate.string, confidence: candidate.confidence,
                         bounds: CGRect(x: (rect.minX + b.minX * rect.width) / w, y: (rect.minY + b.minY * rect.height) / h,
                                        width: b.width * rect.width / w, height: b.height * rect.height / h))
        }
    }
}
