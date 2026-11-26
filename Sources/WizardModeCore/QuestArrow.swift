// SPDX-License-Identifier: GPL-3.0-only
import CoreGraphics
import Foundation
import Vision

public enum QuestArrowDirection: String, Codable, CaseIterable {
    case ahead, aheadRight, right, backRight, behind, backLeft, left, aheadLeft
}

public struct QuestArrowText {
    public let text: String
    public let confidence: Float
    /// Normalized image coordinates, origin at the upper-left.
    public let bounds: CGRect
    public init(text: String, confidence: Float, bounds: CGRect) {
        self.text = text; self.confidence = confidence; self.bounds = bounds
    }
}

public struct QuestArrowReading {
    public let distance: Int
    public let normalizedBounds: CGRect
    public let normalizedTip: CGPoint
    public let normalizedTail: CGPoint
    /// Projected SCREEN bearing: 0 = up, 90 = right, 180 = down, 270 = left.
    /// Perspective foreshortening means this is not a calibrated world yaw angle.
    public let screenAngleDegrees: Double
    public let direction: QuestArrowDirection
    public let confidence: Float
}

/// Read-only, standalone arrow recognition. Both inward neck corners, the head's
/// three corners and the tail's two corners must form one coherent seven-vertex
/// silhouette. A yellow blob/centroid is insufficient, especially under chat.
/// This reader supplies observations only; it does not infer routes or send input.
public enum QuestArrowReader {
    public static let hudRegion = CGRect(x: 0.35, y: 0.73, width: 0.30, height: 0.20)

    public static func read(image: CGImage, text: [QuestArrowText]? = nil,
                            normalizedRegion: CGRect = hudRegion) throws -> QuestArrowReading? {
        guard image.width >= 40, image.height >= 30, valid(normalizedRegion) else { return nil }
        let labels = try text ?? recognizeNumbers(image: image, region: normalizedRegion)
        let numbers = labels.compactMap { label -> (QuestArrowText, Int)? in
            let value = label.text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard label.confidence >= 0.85, valid(label.bounds), (1...5).contains(value.count),
                  value.allSatisfy({ $0 >= "0" && $0 <= "9" }), let integer = Int(value),
                  normalizedRegion.contains(CGPoint(x: label.bounds.midX, y: label.bounds.midY)) else { return nil }
            return (label, integer)
        }
        guard !numbers.isEmpty else { return nil }
        let width = min(1200, image.width)
        let height = max(1, Int(Double(image.height) * Double(width) / Double(image.width)))
        guard let pixels = raster(image, width: width, height: height) else { return nil }
        let x0 = max(0, Int(normalizedRegion.minX * CGFloat(width)))
        let x1 = min(width, Int(ceil(normalizedRegion.maxX * CGFloat(width))))
        let y0 = max(0, Int(normalizedRegion.minY * CGFloat(height)))
        let y1 = min(height, Int(ceil(normalizedRegion.maxY * CGFloat(height))))
        var mask = [Bool](repeating: false, count: width * height)
        for y in y0..<y1 {
            for x in x0..<x1 {
                let p = (y * width + x) * 4
                mask[y * width + x] = pixels[p] >= 170 && pixels[p + 1] >= 160 && pixels[p + 2] <= 90
                    && Int(pixels[p + 1]) * 100 >= Int(pixels[p]) * 80
            }
        }
        // Remove subpixel/JPEG color fringes without inventing a missing shoulder.
        // Radius scales with the analyzed crop, not with the detected heading.
        mask = opened(mask, width: width, height: height, x0: x0, x1: x1, y0: y0, y1: y1,
                      radius: max(1, min(3, (x1 - x0) / 300)))
        var readings: [QuestArrowReading] = []
        for y in y0..<y1 {
            for x in x0..<x1 where mask[y * width + x] {
                var component = [y * width + x]
                mask[y * width + x] = false
                var cursor = 0, minX = x, maxX = x, minY = y, maxY = y
                while cursor < component.count {
                    let p = component[cursor]; cursor += 1
                    let px = p % width, py = p / width
                    minX = min(minX, px); maxX = max(maxX, px)
                    minY = min(minY, py); maxY = max(maxY, py)
                    for (nx, ny) in [(px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)] {
                        if nx >= x0 && nx < x1 && ny >= y0 && ny < y1 && mask[ny * width + nx] {
                            mask[ny * width + nx] = false; component.append(ny * width + nx)
                        }
                    }
                }
                let bw = maxX - minX + 1, bh = maxY - minY + 1
                let relativeWidth = Double(bw) / Double(x1 - x0)
                let relativeHeight = Double(bh) / Double(y1 - y0)
                let fill = Double(component.count) / Double(bw * bh)
                guard (0.08...0.85).contains(relativeWidth), (0.10...0.95).contains(relativeHeight),
                      (0.24...0.93).contains(fill), bw >= 20, bh >= 12,
                      minX > x0, maxX < x1 - 1, minY > y0, maxY < y1 - 1 else { continue }
                let box = CGRect(x: Double(minX) / Double(width), y: Double(minY) / Double(height),
                                 width: Double(bw) / Double(width), height: Double(bh) / Double(height))
                let contained = numbers.filter { label, _ in
                    box.insetBy(dx: -1 / CGFloat(width), dy: -1 / CGFloat(height)).contains(label.bounds)
                        && label.bounds.width < box.width * 0.75 && label.bounds.height < box.height * 0.65
                }
                guard contained.count == 1, let (number, distance) = contained.first,
                      let contour = outline(component, width: width), contour.count >= 12 else { continue }
                let scale = CGFloat(max(bw, bh))
                var fits: [Shape] = []
                for ratio in [0.020, 0.025, 0.030, 0.035, 0.040] {
                    let polygon = simplify(contour, tolerance: scale * ratio)
                    guard let fit = shape(polygon),
                          Double(component.count) / polygonArea(polygon) >= 0.76 else { continue }
                    fits.append(fit)
                }
                guard fits.count >= 2, let best = fits.first,
                      fits.allSatisfy({ cosine($0.axis, best.axis) > 0.97 }) else { continue }
                var angle = atan2(Double(best.axis.x), -Double(best.axis.y)) * 180 / .pi
                if angle < 0 { angle += 360 }
                let direction = QuestArrowDirection.allCases[Int((angle + 22.5) / 45) % 8]
                readings.append(.init(distance: distance, normalizedBounds: box,
                    normalizedTip: CGPoint(x: best.tip.x / CGFloat(width), y: best.tip.y / CGFloat(height)),
                    normalizedTail: CGPoint(x: best.tail.x / CGFloat(width), y: best.tail.y / CGFloat(height)),
                    screenAngleDegrees: angle, direction: direction, confidence: min(0.96, number.confidence)))
            }
        }
        return readings.count == 1 ? readings[0] : nil
    }

    private struct Shape { let tip: CGPoint; let tail: CGPoint; var axis: CGPoint { subtract(tip, tail) } }

    private static func shape(_ p: [CGPoint]) -> Shape? {
        guard p.count == 7 else { return nil }
        let concave = p.indices.filter { i in
            cross(subtract(p[i], p[(i + 6) % 7]), subtract(p[(i + 1) % 7], p[i])) < 0
        }
        guard concave.count == 2 else { return nil }
        func between(_ a: Int, _ b: Int) -> [CGPoint] {
            var result: [CGPoint] = [], i = (a + 1) % 7
            while i != b { result.append(p[i]); i = (i + 1) % 7 }
            return result
        }
        let first = between(concave[0], concave[1]), second = between(concave[1], concave[0])
        let head = first.count == 3 ? first : second
        let tailCorners = first.count == 2 ? first : second
        guard head.count == 3, tailCorners.count == 2 else { return nil }
        let tip = head[1], tail = midpoint(tailCorners[0], tailCorners[1])
        let neck = midpoint(p[concave[0]], p[concave[1]])
        let axis = subtract(tip, tail), shaft = subtract(neck, tail), nose = subtract(tip, neck)
        let neckWidth = distance(p[concave[0]], p[concave[1]])
        let headWidth = distance(head[0], head[2]), tailWidth = distance(tailCorners[0], tailCorners[1])
        guard length(axis) >= 15, neckWidth > 3,
              cosine(axis, shaft) > 0.96, cosine(axis, nose) > 0.90,
              (0.16...0.60).contains(length(nose) / length(axis)),
              (1.35...3.6).contains(headWidth / neckWidth),
              (0.48...2.1).contains(tailWidth / neckWidth),
              abs(cosine(subtract(head[0], head[2]), subtract(tailCorners[0], tailCorners[1]))) > 0.75
        else { return nil }
        return Shape(tip: tip, tail: tail)
    }

    private static func opened(_ mask: [Bool], width: Int, height: Int,
                               x0: Int, x1: Int, y0: Int, y1: Int, radius: Int) -> [Bool] {
        var eroded = [Bool](repeating: false, count: mask.count)
        for y in (y0 + radius)..<(y1 - radius) {
            for x in (x0 + radius)..<(x1 - radius) where mask[y * width + x] {
                var full = true
                for dy in -radius...radius {
                    for dx in -radius...radius where !mask[(y + dy) * width + x + dx] { full = false }
                }
                eroded[y * width + x] = full
            }
        }
        var result = [Bool](repeating: false, count: mask.count)
        for y in (y0 + radius)..<(y1 - radius) {
            for x in (x0 + radius)..<(x1 - radius) where eroded[y * width + x] {
                for dy in -radius...radius {
                    for dx in -radius...radius { result[(y + dy) * width + x + dx] = true }
                }
            }
        }
        return result
    }

    private static func outline(_ component: [Int], width: Int) -> [CGPoint]? {
        let set = Set(component), stride = width + 1
        var edges: [Int: Int] = [:]
        func add(_ x: Int, _ y: Int, _ direction: Int) { edges[y * stride + x, default: 0] |= 1 << direction }
        for p in component {
            let x = p % width, y = p / width
            if !set.contains(p - width) { add(x, y, 0) }
            if !set.contains(p + 1) { add(x + 1, y, 1) }
            if !set.contains(p + width) { add(x + 1, y + 1, 2) }
            if !set.contains(p - 1) { add(x, y + 1, 3) }
        }
        guard let start = edges.keys.min() else { return nil }
        let offsets = [1, stride, -1, -stride]
        var current = start, direction = 0, points: [CGPoint] = []
        for _ in 0..<(edges.count * 2) {
            points.append(CGPoint(x: current % stride, y: current / stride))
            guard let options = edges[current],
                  let next = [(direction + 1) % 4, direction, (direction + 3) % 4, (direction + 2) % 4]
                    .first(where: { options & (1 << $0) != 0 }) else { return nil }
            direction = next; current += offsets[next]
            if current == start { return points }
        }
        return nil
    }

    private static func simplify(_ points: [CGPoint], tolerance: CGFloat) -> [CGPoint] {
        guard let first = points.first, points.count > 2 else { return points }
        let farthest = points.indices.max { distance(points[$0], first) < distance(points[$1], first) }!
        guard farthest > 0 else { return [] }
        return Array(rdp(Array(points[...farthest]), tolerance: tolerance).dropLast())
            + Array(rdp(Array(points[farthest...]) + [first], tolerance: tolerance).dropLast())
    }
    private static func rdp(_ points: [CGPoint], tolerance: CGFloat) -> [CGPoint] {
        guard points.count > 2 else { return points }
        let first = points[0], last = points[points.count - 1], axis = subtract(last, first)
        var best = 0, deviation: CGFloat = 0
        for i in 1..<(points.count - 1) {
            let value = length(axis) > 0 ? abs(cross(axis, subtract(points[i], first))) / length(axis) : distance(points[i], first)
            if value > deviation { deviation = value; best = i }
        }
        if deviation > tolerance {
            return Array(rdp(Array(points[...best]), tolerance: tolerance).dropLast())
                + rdp(Array(points[best...]), tolerance: tolerance)
        }
        return [first, last]
    }
    private static func polygonArea(_ polygon: [CGPoint]) -> Double {
        abs(polygon.indices.reduce(0.0) { sum, i in
            let a = polygon[i], b = polygon[(i + 1) % polygon.count]
            return sum + Double(a.x * b.y - a.y * b.x)
        }) * 0.5
    }
    private static func subtract(_ a: CGPoint, _ b: CGPoint) -> CGPoint { CGPoint(x: a.x - b.x, y: a.y - b.y) }
    private static func midpoint(_ a: CGPoint, _ b: CGPoint) -> CGPoint { CGPoint(x: (a.x + b.x) * 0.5, y: (a.y + b.y) * 0.5) }
    private static func cross(_ a: CGPoint, _ b: CGPoint) -> CGFloat { a.x * b.y - a.y * b.x }
    private static func length(_ a: CGPoint) -> CGFloat { hypot(a.x, a.y) }
    private static func distance(_ a: CGPoint, _ b: CGPoint) -> CGFloat { length(subtract(a, b)) }
    private static func cosine(_ a: CGPoint, _ b: CGPoint) -> CGFloat {
        let denominator = length(a) * length(b)
        return denominator > 0 ? (a.x * b.x + a.y * b.y) / denominator : -1
    }
    private static func valid(_ b: CGRect) -> Bool {
        [b.minX, b.minY, b.width, b.height].allSatisfy(\.isFinite)
            && b.minX >= 0 && b.minY >= 0 && b.maxX <= 1 && b.maxY <= 1 && b.width > 0 && b.height > 0
    }
    private static func raster(_ image: CGImage, width: Int, height: Int) -> [UInt8]? {
        var bytes = [UInt8](repeating: 0, count: width * height * 4)
        let success = bytes.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(data: buffer.baseAddress, width: width, height: height,
                bitsPerComponent: 8, bytesPerRow: width * 4, space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue) else { return false }
            context.interpolationQuality = .medium
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return true
        }
        return success ? bytes : nil
    }
    private static func recognizeNumbers(image: CGImage, region: CGRect) throws -> [QuestArrowText] {
        let rect = CGRect(x: region.minX * CGFloat(image.width), y: region.minY * CGFloat(image.height),
                          width: region.width * CGFloat(image.width), height: region.height * CGFloat(image.height)).integral
        guard var crop = image.cropping(to: rect) else { return [] }
        if crop.width < 600 {
            let scale = CGFloat(600) / CGFloat(crop.width)
            if let context = CGContext(data: nil, width: 600, height: Int(CGFloat(crop.height) * scale),
                bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) {
                context.interpolationQuality = .high
                context.draw(crop, in: CGRect(x: 0, y: 0, width: context.width, height: context.height))
                if let resized = context.makeImage() { crop = resized }
            }
        }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate; request.usesLanguageCorrection = false
        request.recognitionLanguages = ["en-US"]
        try VNImageRequestHandler(cgImage: crop).perform([request])
        return (request.results ?? []).compactMap { result in
            guard let text = result.topCandidates(1).first else { return nil }
            let box = result.boundingBox
            let normalized = CGRect(x: (rect.minX + box.minX * rect.width) / CGFloat(image.width),
                y: (rect.minY + (1 - box.maxY) * rect.height) / CGFloat(image.height),
                width: box.width * rect.width / CGFloat(image.width), height: box.height * rect.height / CGFloat(image.height))
            return QuestArrowText(text: text.string, confidence: text.confidence, bounds: normalized)
        }
    }
}
