// SPDX-License-Identifier: GPL-3.0-only
import CoreGraphics
import Foundation

/// The distance printed inside the yellow HUD arrow, never a world coordinate or bearing.
public struct QuestArrowObservation: Equatable {
    public let windowID: CGWindowID
    public let capturedAt: Date
    public let normalizedBounds: CGRect
    public let distance: Int
    public let confidence: Float

    public init(windowID: CGWindowID, capturedAt: Date, normalizedBounds: CGRect,
                distance: Int, confidence: Float) {
        self.windowID = windowID; self.capturedAt = capturedAt
        self.normalizedBounds = normalizedBounds; self.distance = distance
        self.confidence = confidence
    }
}

public enum QuestArrowVision {
    /// Reads a unique numeric OCR line enclosed by a connected yellow arrow-sized HUD body.
    /// This is intentionally distance-only: a perspective glyph does not prove a safe route
    /// or the result of a movement key. The image and lines must be the same capture.
    public static func observe(image: CGImage, windowID: CGWindowID, capturedAt: Date,
                               lines: [WizardTextLine]) -> QuestArrowObservation? {
        guard image.width >= 400, image.height >= 260 else { return nil }
        let numbers = lines.compactMap { line -> (WizardTextLine, Int)? in
            let text = line.text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard line.confidence >= 0.9, (1...5).contains(text.count),
                  text.allSatisfy({ $0 >= "0" && $0 <= "9" }), let value = Int(text),
                  (0.35...0.65).contains(line.bounds.midX),
                  (0.74...0.92).contains(line.bounds.midY) else { return nil }
            return (line, value)
        }
        guard !numbers.isEmpty else { return nil }
        let width = min(960, image.width)
        let height = max(1, Int(Double(image.height) * Double(width) / Double(image.width)))
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        let rendered = bytes.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(data: buffer.baseAddress, width: width, height: height,
                bitsPerComponent: 8, bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue)
                else { return false }
            context.interpolationQuality = .medium
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        guard rendered else { return nil }
        let x0 = Int(Double(width) * 0.34), x1 = Int(Double(width) * 0.66)
        let y0 = Int(Double(height) * 0.72), y1 = Int(Double(height) * 0.93)
        var mask = [Bool](repeating: false, count: width * height)
        for y in y0..<y1 {
            for x in x0..<x1 {
                let p = (y * width + x) * 4
                mask[y * width + x] = bytes[p] >= 210 && bytes[p + 1] >= 200 && bytes[p + 2] <= 85
                    && Int(bytes[p + 1]) * 100 >= Int(bytes[p]) * 82
            }
        }
        var candidates: [(CGRect, WizardTextLine, Int)] = []
        for y in y0..<y1 {
            for x in x0..<x1 where mask[y * width + x] {
                var queue = [y * width + x]
                mask[y * width + x] = false
                var cursor = 0, minX = x, maxX = x, minY = y, maxY = y
                while cursor < queue.count {
                    let p = queue[cursor]; cursor += 1
                    let px = p % width, py = p / width
                    minX = min(minX, px); maxX = max(maxX, px)
                    minY = min(minY, py); maxY = max(maxY, py)
                    for (nx, ny) in [(px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)] {
                        if nx >= x0 && nx < x1 && ny >= y0 && ny < y1 && mask[ny * width + nx] {
                            mask[ny * width + nx] = false; queue.append(ny * width + nx)
                        }
                    }
                }
                let box = CGRect(x: Double(minX) / Double(width), y: Double(minY) / Double(height),
                    width: Double(maxX - minX + 1) / Double(width), height: Double(maxY - minY + 1) / Double(height))
                let fill = Double(queue.count) / Double((maxX - minX + 1) * (maxY - minY + 1))
                guard (0.025...0.13).contains(box.width), (0.025...0.15).contains(box.height),
                      (0.25...0.93).contains(fill), box.minY > 0.73, box.maxY < 0.925 else { continue }
                let enclosed = numbers.filter { line, _ in
                    box.contains(CGPoint(x: line.bounds.midX, y: line.bounds.midY))
                        && box.insetBy(dx: -0.005, dy: -0.005).contains(line.bounds)
                        && line.bounds.width < box.width * 0.85
                        && line.bounds.height < box.height * 0.65
                }
                if enclosed.count == 1 { candidates.append((box, enclosed[0].0, enclosed[0].1)) }
            }
        }
        guard candidates.count == 1 else { return nil }
        let (box, line, number) = candidates[0]
        return QuestArrowObservation(windowID: windowID, capturedAt: capturedAt,
            normalizedBounds: box, distance: number, confidence: min(0.98, line.confidence))
    }
}
