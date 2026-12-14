import Foundation

public struct RookEndpointConfig: Codable, Equatable, Sendable {
    public var lanBaseURLString: String
    public var remoteBaseURLString: String

    public init(lanBaseURLString: String = "", remoteBaseURLString: String = "") {
        self.lanBaseURLString = lanBaseURLString
        self.remoteBaseURLString = remoteBaseURLString
    }

    /// Normalizes a user-supplied base URL string (adds scheme if omitted, strips trailing slash).
    public static func normalizedURL(from raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        let withScheme: String
        if trimmed.contains("://") {
            withScheme = trimmed
        } else {
            let lower = trimmed.lowercased()
            let hostPart = lower.split(separator: "/").first.map(String.init) ?? lower
            let hostOnly = hostPart.split(separator: ":").first.map(String.init) ?? hostPart
            let isLikelyLocal = hostOnly == "localhost"
                || hostOnly.hasSuffix(".local")
                || hostOnly.split(separator: ".").allSatisfy { Int($0) != nil }
            withScheme = (isLikelyLocal ? "http://" : "https://") + trimmed
        }

        guard var components = URLComponents(string: withScheme),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host,
              !host.isEmpty else {
            return nil
        }

        components.scheme = scheme
        while components.path.hasSuffix("/") {
            components.path.removeLast()
        }
        components.query = nil
        components.fragment = nil
        return components.url
    }

    /// Returns candidate base URLs in failover order: LAN first, then remote/VPN.
    public func candidateBaseURLs() -> [URL] {
        var result: [URL] = []
        if let lan = Self.normalizedURL(from: lanBaseURLString) {
            result.append(lan)
        }
        if let remote = Self.normalizedURL(from: remoteBaseURLString),
           !result.contains(remote) {
            result.append(remote)
        }
        return result
    }

    /// Returns candidate base URLs tagged with their route type (LAN first, then remote/VPN).
    public func taggedCandidates() -> [(route: RookEndpointRoute, url: URL)] {
        var result: [(RookEndpointRoute, URL)] = []
        if let lan = Self.normalizedURL(from: lanBaseURLString) {
            result.append((.lan, lan))
        }
        if let remote = Self.normalizedURL(from: remoteBaseURLString),
           !result.contains(where: { $0.1 == remote }) {
            result.append((.remote, remote))
        }
        return result
    }

    /// Computes the exact Origin header expected by Rook (`<scheme>://<host>[:<port>]`, omitting default ports).
    public func originHeader(for base: URL) -> String? {
        guard let scheme = base.scheme?.lowercased(),
              let host = base.host,
              !host.isEmpty else {
            return nil
        }
        let formattedHost = host.contains(":") ? "[\(host)]" : host
        if let port = base.port {
            let isDefault = (scheme == "http" && port == 80) || (scheme == "https" && port == 443)
            if !isDefault {
                return "\(scheme)://\(formattedHost):\(port)"
            }
        }
        return "\(scheme)://\(formattedHost)"
    }

    public func endpointURL(base: URL, path: String, queryItems: [URLQueryItem] = []) -> URL? {
        guard var components = URLComponents(url: base, resolvingAgainstBaseURL: false) else {
            return nil
        }
        let normalizedPath = path.hasPrefix("/") ? path : "/\(path)"
        let existingPath = components.path.hasSuffix("/") ? String(components.path.dropLast()) : components.path
        components.path = existingPath + normalizedPath
        components.queryItems = queryItems.isEmpty ? nil : queryItems
        return components.url
    }

    public func speechURL(base: URL, speechID: String, format: String = "m4a") -> URL? {
        endpointURL(
            base: base,
            path: "/speech/\(speechID)",
            queryItems: [URLQueryItem(name: "format", value: format)]
        )
    }

    public func turnSpeechURL(base: URL, turnID: String, format: String = "m4a") -> URL? {
        endpointURL(
            base: base,
            path: "/speech/turn/\(turnID)",
            queryItems: [URLQueryItem(name: "format", value: format)]
        )
    }

    public func eventsURL(base: URL, after cursor: Int) -> URL? {
        endpointURL(
            base: base,
            path: "/events",
            queryItems: [URLQueryItem(name: "after", value: String(max(0, cursor)))]
        )
    }
}

public enum RookEndpointRoute: String, Codable, Equatable, Sendable {
    case lan = "LAN"
    case remote = "Remote VPN"
}

public struct RookDeviceInfo: Codable, Equatable, Sendable {
    public let id: String
    public let name: String

    public init(id: String, name: String) {
        self.id = id
        self.name = name
    }
}

public struct RookPairResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let device: RookDeviceInfo

    public init(ok: Bool, device: RookDeviceInfo) {
        self.ok = ok
        self.device = device
    }
}

public struct RookCommandResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let turn: String?
    public let status: String?
    public let state: String?
    public let error: String?

    public init(
        ok: Bool,
        turn: String? = nil,
        status: String? = nil,
        state: String? = nil,
        error: String? = nil
    ) {
        self.ok = ok
        self.turn = turn
        self.status = status
        self.state = state
        self.error = error
    }
}

public struct RookExchange: Codable, Identifiable, Equatable, Sendable {
    public let turn: String
    public let source: String
    public let client: String
    public let text: String
    public let state: String
    public let answer: String?
    public let at: Double

    public var id: String { turn }

    public init(
        turn: String,
        source: String = "typed",
        client: String = "",
        text: String,
        state: String,
        answer: String? = nil,
        at: Double = 0
    ) {
        self.turn = turn
        self.source = source
        self.client = client
        self.text = text
        self.state = state
        self.answer = answer
        self.at = at
    }

    public var isAnswered: Bool {
        guard let answer, !answer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        return state == "answered" || state == "closed"
    }

    public var isInFlight: Bool {
        state == "queued" || state == "hearing" || state == "accepted" || state == "thinking" || state == "speaking"
    }

    public var displayReply: String? {
        guard let answer else { return nil }
        let trimmed = answer.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    /// The spoken lead paragraph (before the first blank line), shown directly in the scrolling chat.
    public var spokenParagraph: String? {
        guard let reply = displayReply else { return nil }
        let normalized = reply.replacingOccurrences(of: "\r\n", with: "\n")
        if let range = normalized.range(of: "\n\n") {
            let lead = normalized[..<range.lowerBound].trimmingCharacters(in: .whitespacesAndNewlines)
            return lead.isEmpty ? reply : lead
        }
        return reply
    }

    /// Any unspoken written details after the first blank line, tucked behind an expandable chevron.
    public var writtenDetails: String? {
        guard let reply = displayReply else { return nil }
        let normalized = reply.replacingOccurrences(of: "\r\n", with: "\n")
        guard let range = normalized.range(of: "\n\n") else { return nil }
        let rest = normalized[range.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines)
        return rest.isEmpty ? nil : rest
    }

    /// True for human-initiated prompts (`spoken`, `typed`, or legacy empty source).
    public var isHumanPrompt: Bool {
        let lower = source.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return lower.isEmpty || lower == "spoken" || lower == "typed"
    }

    /// True when an internal/proactive turn answered with silent `PASS` and should be hidden from the transcript.
    public var isSilentPass: Bool {
        guard !isHumanPrompt, let reply = displayReply else { return false }
        return reply.uppercased() == "PASS"
    }

    /// True when this turn was spoken or typed directly at the desktop computer.
    public var isDesktopHumanTurn: Bool {
        client.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "desktop" && isHumanPrompt
    }

    /// Server-authoritative check for whether this turn should auto-play and post a Lock Screen banner on the phone.
    /// When `route` is provided by the server ("phone" or "desktop"), trust it directly; when absent, fail closed
    /// so only turns explicitly originated by a non-desktop device auto-play (never echoing desktop/unknown replays).
    public func shouldAutoDeliverOnPhone(route: String?) -> Bool {
        if isSilentPass { return false }
        if let route = route?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(), !route.isEmpty {
            return route == "phone"
        }
        let trimmedClient = client.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return !trimmedClient.isEmpty && trimmedClient != "desktop"
    }

    /// Human-readable label used for folded internal prompts (matching Rook's phone web UI).
    public var internalPromptLabel: String {
        switch source.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "startup":
            return "Startup prompt"
        case "watch":
            return "Watcher context"
        case "batch":
            return "Queued updates prompt"
        case "timer":
            return "Timer prompt"
        default:
            return "System prompt"
        }
    }

    /// Short uppercase metadata label shown beside the timestamp in the transcript.
    public var sourceMetadataLabel: String {
        let lower = source.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch lower {
        case "", "typed":
            return "TYPED"
        case "spoken":
            return "SPOKEN"
        case "watch":
            return "WATCHER"
        case "startup":
            return "STARTUP"
        case "batch":
            return "QUEUED"
        case "timer":
            return "TIMER"
        default:
            return lower.uppercased()
        }
    }

    /// Concise first-paragraph spoken preview used for Lock Screen notifications and Now Playing metadata.
    public var spokenPreview: String? {
        guard let reply = displayReply else { return nil }
        let lead = reply.components(separatedBy: "\n\n").first?.trimmingCharacters(in: .whitespacesAndNewlines) ?? reply
        return lead.isEmpty ? reply : lead
    }

    private enum CodingKeys: String, CodingKey {
        case turn, source, client, text, state, answer, at
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.turn = try container.decode(String.self, forKey: .turn)
        self.source = try container.decodeIfPresent(String.self, forKey: .source) ?? "typed"
        self.client = try container.decodeIfPresent(String.self, forKey: .client) ?? ""
        self.text = try container.decodeIfPresent(String.self, forKey: .text) ?? ""
        self.state = try container.decodeIfPresent(String.self, forKey: .state) ?? "queued"
        self.answer = try container.decodeIfPresent(String.self, forKey: .answer)
        self.at = try container.decodeIfPresent(Double.self, forKey: .at) ?? 0
    }
}

public struct RookNotice: Codable, Identifiable, Equatable, Sendable {
    public let id: Int
    public let kind: String
    public let at: Double

    public init(id: Int, kind: String, at: Double) {
        self.id = id
        self.kind = kind
        self.at = at
    }
}

public struct RookFocus: Codable, Equatable, Sendable {
    public let topic: String?
    public let until: Double?

    public init(topic: String?, until: Double?) {
        self.topic = topic
        self.until = until
    }
}

public struct RookCard: Codable, Equatable, Sendable, Identifiable {
    public let id: String
    public let turn: String?
    public let tool: String?
    public let question: String?
    public let options: [String]
    public let desk: Bool
    public let count: Int

    public init(
        id: String,
        turn: String? = nil,
        tool: String? = nil,
        question: String? = nil,
        options: [String] = [],
        desk: Bool = false,
        count: Int = 1
    ) {
        self.id = id
        self.turn = turn
        self.tool = tool
        self.question = question
        self.options = options
        self.desk = desk
        self.count = count
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.id = try container.decode(String.self, forKey: .id)
        self.turn = try container.decodeIfPresent(String.self, forKey: .turn)
        self.tool = try container.decodeIfPresent(String.self, forKey: .tool)
        self.question = try container.decodeIfPresent(String.self, forKey: .question)
        self.options = try container.decodeIfPresent([String].self, forKey: .options) ?? []
        self.desk = try container.decodeIfPresent(Bool.self, forKey: .desk) ?? false
        self.count = try container.decodeIfPresent(Int.self, forKey: .count) ?? 1
    }

    public var displayQuestion: String {
        let trimmed = (question ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        if let tool, !tool.isEmpty { return "Approve \(tool)?" }
        return "Waiting for your approval."
    }
}

public struct RookCardEventPayload: Codable, Equatable, Sendable {
    public let id: String?
    public let state: String?
    public let turn: String?
    public let tool: String?
    public let question: String?
    public let options: [String]?
    public let desk: Bool?
    public let count: Int?

    public var asCard: RookCard? {
        guard state != "resolved", let id, !id.isEmpty else { return nil }
        return RookCard(
            id: id,
            turn: turn,
            tool: tool,
            question: question,
            options: options ?? [],
            desk: desk ?? false,
            count: count ?? 1
        )
    }
}

public struct RookActivityLine: Codable, Equatable, Sendable {
    public let turn: String?
    public let kind: String
    public let label: String
    public let icon: String?

    public init(turn: String? = nil, kind: String, label: String, icon: String? = nil) {
        self.turn = turn
        self.kind = kind
        self.label = label
        self.icon = icon
    }
}

public struct RookImageUploadResponse: Codable, Equatable, Sendable {
    public let ok: Bool
    public let image: String?
    public let error: String?

    public init(ok: Bool, image: String? = nil, error: String? = nil) {
        self.ok = ok
        self.image = image
        self.error = error
    }
}

public struct RookImageAttachment: Equatable, Sendable {
    public let data: Data
    public let contentType: String
    public let label: String?

    public init(data: Data, contentType: String = "image/jpeg", label: String? = nil) {
        self.data = data
        self.contentType = contentType
        self.label = label
    }
}

/// Discovered `_rook._tcp` Bonjour/mDNS service on the home LAN.
public struct RookBonjourService: Identifiable, Equatable, Hashable, Sendable {
    public let id: String
    public let name: String
    public let host: String
    public let port: Int
    public let scheme: String

    public init(name: String, host: String, port: Int, scheme: String = "https") {
        let cleanedHost = Self.cleanHost(host)
        let cleanedScheme = scheme.lowercased() == "http" ? "http" : "https"
        self.name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        self.host = cleanedHost
        self.port = port
        self.scheme = cleanedScheme
        self.id = "\(cleanedScheme)://\(cleanedHost):\(port)"
    }

    public var baseURLString: String {
        let isDefaultPort = (scheme == "http" && port == 80) || (scheme == "https" && port == 443)
        if isDefaultPort {
            return "\(scheme)://\(host)"
        }
        return "\(scheme)://\(host):\(port)"
    }

    public static func cleanHost(_ raw: String) -> String {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmed.hasSuffix(".") {
            trimmed.removeLast()
        }
        return trimmed
    }
}

public struct RookSnapshot: Codable, Equatable, Sendable {
    public let protocolVersion: Int
    public let cursor: Int
    public let state: String
    public let dark: Bool
    public let requests: [RookExchange]
    public let notices: [RookNotice]
    public let focus: RookFocus?
    public let card: RookCard?
    public let activity: [RookActivityLine]

    public init(
        protocolVersion: Int = 4,
        cursor: Int = 0,
        state: String = "ready",
        dark: Bool = false,
        requests: [RookExchange] = [],
        notices: [RookNotice] = [],
        focus: RookFocus? = nil,
        card: RookCard? = nil,
        activity: [RookActivityLine] = []
    ) {
        self.protocolVersion = protocolVersion
        self.cursor = cursor
        self.state = state
        self.dark = dark
        self.requests = requests
        self.notices = notices
        self.focus = focus
        self.card = card
        self.activity = activity
    }

    public var latestExchange: RookExchange? {
        requests.last
    }

    public var latestAnsweredExchange: RookExchange? {
        requests.last(where: { $0.isAnswered })
    }

    private enum CodingKeys: String, CodingKey {
        case protocolVersion = "protocol"
        case cursor
        case state
        case dark
        case requests
        case notices
        case focus
        case card
        case activity
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.protocolVersion = try container.decodeIfPresent(Int.self, forKey: .protocolVersion) ?? 1
        self.cursor = try container.decodeIfPresent(Int.self, forKey: .cursor) ?? 0
        self.state = try container.decodeIfPresent(String.self, forKey: .state) ?? "ready"
        self.dark = try container.decodeIfPresent(Bool.self, forKey: .dark) ?? false
        self.requests = try container.decodeIfPresent([RookExchange].self, forKey: .requests) ?? []
        self.notices = try container.decodeIfPresent([RookNotice].self, forKey: .notices) ?? []
        self.focus = try container.decodeIfPresent(RookFocus.self, forKey: .focus)
        self.card = try container.decodeIfPresent(RookCard.self, forKey: .card)
        self.activity = try container.decodeIfPresent([RookActivityLine].self, forKey: .activity) ?? []
    }
}

public struct RookEvent: Equatable, Sendable {
    public let id: Int?
    public let event: String
    public let data: String

    public init(id: Int? = nil, event: String = "message", data: String) {
        self.id = id
        self.event = event
        self.data = data
    }

    public func decodePayload<T: Decodable>(_ type: T.Type) -> T? {
        guard let bytes = data.data(using: .utf8) else { return nil }
        return try? JSONDecoder().decode(T.self, from: bytes)
    }
}

public struct RookSpeechEventPayload: Codable, Equatable, Sendable {
    public let turn: String
    public let index: Int?
    public let id: String
    public let text: String?
    public let device: String?
    public let live: Bool?

    public init(
        turn: String,
        index: Int? = nil,
        id: String,
        text: String? = nil,
        device: String? = nil,
        live: Bool? = nil
    ) {
        self.turn = turn
        self.index = index
        self.id = id
        self.text = text
        self.device = device
        self.live = live
    }
}

public struct RookRequestEventPayload: Codable, Equatable, Sendable {
    public let turn: String
    public let state: String
    public let text: String?
    public let answer: String?
    public let source: String?
    public let client: String?
    public let reason: String?
    public let route: String?

    public init(
        turn: String,
        state: String,
        text: String? = nil,
        answer: String? = nil,
        source: String? = nil,
        client: String? = nil,
        reason: String? = nil,
        route: String? = nil
    ) {
        self.turn = turn
        self.state = state
        self.text = text
        self.answer = answer
        self.source = source
        self.client = client
        self.reason = reason
        self.route = route
    }
}

public struct RookStateEventPayload: Codable, Equatable, Sendable {
    public let state: String
    public let live: Bool?

    public init(state: String, live: Bool? = nil) {
        self.state = state
        self.live = live
    }
}

public struct RookDraftEventPayload: Codable, Equatable, Sendable {
    public let turn: String
    public let text: String
    public let live: Bool?

    public init(turn: String, text: String, live: Bool? = nil) {
        self.turn = turn
        self.text = text
        self.live = live
    }
}

public struct RookNoticeEventPayload: Codable, Equatable, Sendable {
    public let id: Int?
    public let kind: String?
    public let turn: String?
    public let text: String?
    public let summary: String?
    public let at: Double?
    public let route: String?

    public init(
        id: Int? = nil,
        kind: String? = nil,
        turn: String? = nil,
        text: String? = nil,
        summary: String? = nil,
        at: Double? = nil,
        route: String? = nil
    ) {
        self.id = id
        self.kind = kind
        self.turn = turn
        self.text = text
        self.summary = summary
        self.at = at
        self.route = route
    }

    public var displayBody: String? {
        let candidate = (text ?? summary ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return candidate.isEmpty ? nil : candidate
    }
}

/// Builds a tiny in-memory zero-amplitude PCM WAV clip for optional background audio keepalive.
public enum SilentWAVGenerator {
    public static func makeData(sampleRate: UInt32 = 8_000, durationSeconds: UInt32 = 1) -> Data {
        let channels: UInt16 = 1
        let bitsPerSample: UInt16 = 16
        let bytesPerSample = UInt32(bitsPerSample / 8)
        let dataSize = sampleRate * UInt32(channels) * bytesPerSample * max(1, durationSeconds)
        let chunkSize = 36 + dataSize
        let byteRate = sampleRate * UInt32(channels) * bytesPerSample
        let blockAlign = channels * (bitsPerSample / 8)

        var data = Data(capacity: Int(44 + dataSize))
        func appendLE<T: FixedWidthInteger>(_ value: T) {
            var le = value.littleEndian
            withUnsafeBytes(of: &le) { data.append(contentsOf: $0) }
        }

        data.append(contentsOf: [0x52, 0x49, 0x46, 0x46]) // "RIFF"
        appendLE(chunkSize)
        data.append(contentsOf: [0x57, 0x41, 0x56, 0x45]) // "WAVE"
        data.append(contentsOf: [0x66, 0x6D, 0x74, 0x20]) // "fmt "
        appendLE(UInt32(16))                              // Subchunk1Size (PCM)
        appendLE(UInt16(1))                               // AudioFormat (1 = PCM)
        appendLE(channels)
        appendLE(sampleRate)
        appendLE(byteRate)
        appendLE(blockAlign)
        appendLE(bitsPerSample)
        data.append(contentsOf: [0x64, 0x61, 0x74, 0x61]) // "data"
        appendLE(dataSize)
        data.append(Data(count: Int(dataSize)))           // Zero-amplitude silent PCM frames
        return data
    }
}

/// Snapshot of device call/audio state used to hold Background updates playback while busy.
public struct BusyStatus: Equatable, Sendable {
    public let inCall: Bool
    public let bluetoothHFPActive: Bool
    public let otherAudioActive: Bool
    public let headphonesConnected: Bool

    public init(
        inCall: Bool = false,
        bluetoothHFPActive: Bool = false,
        otherAudioActive: Bool = false,
        headphonesConnected: Bool = false
    ) {
        self.inCall = inCall
        self.bluetoothHFPActive = bluetoothHFPActive
        self.otherAudioActive = otherAudioActive
        self.headphonesConnected = headphonesConnected
    }

    public var isBusy: Bool {
        inCall || bluetoothHFPActive || otherAudioActive
    }

    public var shouldHoldWalkAwayPlayback: Bool {
        isBusy
    }

    public var canAutoPlayWalkAway: Bool {
        !isBusy && headphonesConnected
    }

    public var reasonSummary: String? {
        if inCall {
            return "On a call"
        }
        if bluetoothHFPActive {
            return "Bluetooth call mic active"
        }
        if otherAudioActive {
            return "Other audio playing"
        }
        return nil
    }
}
