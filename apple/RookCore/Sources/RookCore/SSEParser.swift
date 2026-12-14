import Foundation

/// Pure incremental Server-Sent Events (SSE) frame parser supporting `id:`, `event:`, and `data:` fields.
public struct SSEParser: Sendable {
    private var byteBuffer = Data()
    private var lineBuffer = ""
    private var pendingCR = false

    private var currentID: Int?
    private var currentEvent: String?
    private var currentDataLines: [String] = []
    private var hasEventFields = false

    public init() {}

    public mutating func reset() {
        byteBuffer.removeAll(keepingCapacity: false)
        lineBuffer.removeAll(keepingCapacity: false)
        pendingCR = false
        clearCurrentFrame()
    }

    public mutating func feed(_ data: Data) -> [RookEvent] {
        guard !data.isEmpty else { return [] }
        byteBuffer.append(data)

        // Extract the longest valid UTF-8 prefix so multi-byte sequences split across chunks decode cleanly.
        let validCount = Self.validUTF8PrefixLength(byteBuffer)
        guard validCount > 0 else { return [] }

        let validSlice = byteBuffer.prefix(validCount)
        byteBuffer.removeFirst(validCount)

        guard let text = String(data: validSlice, encoding: .utf8) else {
            return []
        }
        return feed(text)
    }

    public mutating func feed(_ chunk: String) -> [RookEvent] {
        guard !chunk.isEmpty else { return [] }
        var emitted: [RookEvent] = []

        for scalar in chunk.unicodeScalars {
            if pendingCR {
                pendingCR = false
                if scalar == "\n" {
                    continue
                }
            }

            if scalar == "\r" {
                if let event = processLine(lineBuffer) {
                    emitted.append(event)
                }
                lineBuffer.removeAll(keepingCapacity: true)
                pendingCR = true
            } else if scalar == "\n" {
                if let event = processLine(lineBuffer) {
                    emitted.append(event)
                }
                lineBuffer.removeAll(keepingCapacity: true)
            } else {
                lineBuffer.unicodeScalars.append(scalar)
            }
        }

        return emitted
    }

    private mutating func processLine(_ line: String) -> RookEvent? {
        if line.isEmpty {
            return flushFrame()
        }

        // Comment line (e.g. `: hello` or `: keepalive`).
        if line.hasPrefix(":") {
            return nil
        }

        let field: String
        let value: String
        if let colonIndex = line.firstIndex(of: ":") {
            field = String(line[..<colonIndex])
            var valueStart = line.index(after: colonIndex)
            if valueStart < line.endIndex, line[valueStart] == " " {
                valueStart = line.index(after: valueStart)
            }
            value = String(line[valueStart...])
        } else {
            field = line
            value = ""
        }

        switch field {
        case "id":
            if let parsed = Int(value.trimmingCharacters(in: .whitespaces)) {
                currentID = parsed
                hasEventFields = true
            }
        case "event":
            currentEvent = value
            hasEventFields = true
        case "data":
            currentDataLines.append(value)
            hasEventFields = true
        case "retry":
            break
        default:
            break
        }

        return nil
    }

    private mutating func flushFrame() -> RookEvent? {
        defer { clearCurrentFrame() }
        guard hasEventFields else { return nil }
        guard !currentDataLines.isEmpty || currentEvent != nil else { return nil }

        let eventName = (currentEvent?.isEmpty == false) ? currentEvent! : "message"
        let payload = currentDataLines.joined(separator: "\n")
        return RookEvent(id: currentID, event: eventName, data: payload)
    }

    private mutating func clearCurrentFrame() {
        currentID = nil
        currentEvent = nil
        currentDataLines.removeAll(keepingCapacity: true)
        hasEventFields = false
    }

    /// Returns the number of leading bytes that form complete UTF-8 scalar sequences.
    private static func validUTF8PrefixLength(_ data: Data) -> Int {
        let count = data.count
        guard count > 0 else { return 0 }

        // Check up to the last 3 bytes for an incomplete trailing multi-byte UTF-8 sequence.
        let scanStart = max(0, count - 3)
        for index in stride(from: count - 1, through: scanStart, by: -1) {
            let byte = data[data.startIndex + index]
            if (byte & 0b1000_0000) == 0 {
                // ASCII byte completes everything up to and including it.
                return count
            }
            if (byte & 0b1100_0000) == 0b1100_0000 {
                let expectedLength: Int
                if (byte & 0b1110_0000) == 0b1100_0000 {
                    expectedLength = 2
                } else if (byte & 0b1111_0000) == 0b1110_0000 {
                    expectedLength = 3
                } else if (byte & 0b1111_1000) == 0b1111_0000 {
                    expectedLength = 4
                } else {
                    return count
                }
                let available = count - index
                return available < expectedLength ? index : count
            }
        }
        return count
    }
}
