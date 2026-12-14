import Foundation
import Security

public enum RookClientError: LocalizedError, Equatable, Sendable {
    case noEndpointsConfigured
    case invalidURL(String)
    case unauthenticated
    case forbidden(String)
    case unreachable(String)
    case serverError(statusCode: Int, message: String)
    case decodingFailed(String)
    case missingPairingCookie

    public var errorDescription: String? {
        switch self {
        case .noEndpointsConfigured:
            return "Configure your Rook LAN or remote VPN address first."
        case .invalidURL(let raw):
            return "Invalid Rook server URL: \(raw)"
        case .unauthenticated:
            return "Device is not paired or pairing was revoked. Pair again with a code from Rook."
        case .forbidden(let message):
            return message
        case .unreachable(let message):
            return message
        case .serverError(_, let message):
            return message
        case .decodingFailed(let detail):
            return "Unexpected response from Rook: \(detail)"
        case .missingPairingCookie:
            return "Rook accepted pairing but did not return a device token cookie."
        }
    }
}

public protocol RookTokenStore: Sendable {
    func loadToken() -> String?
    func saveToken(_ token: String) throws
    func clearToken()
}

/// Keychain-backed token store requiring no App Groups or special entitlements.
public final class KeychainTokenStore: RookTokenStore, @unchecked Sendable {
    private let service: String
    private let account: String

    public init(service: String = "com.rook.companion.device-token", account: String = "rook_device") {
        self.service = service
        self.account = account
    }

    public func loadToken() -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess,
              let data = result as? Data,
              let token = String(data: data, encoding: .utf8),
              !token.isEmpty else {
            return nil
        }
        return token
    }

    public func saveToken(_ token: String) throws {
        let data = Data(token.utf8)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let updateStatus = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return
        }
        var addQuery = query
        addQuery[kSecValueData as String] = data
        addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        let addStatus = SecItemAdd(addQuery as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw RookClientError.serverError(statusCode: Int(addStatus), message: "Could not save device token in Keychain.")
        }
    }

    public func clearToken() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}

public actor RookClient {
    public static let cookieName = "rook_device"

    public private(set) var config: RookEndpointConfig
    public private(set) var deviceToken: String?
    public private(set) var activeBaseURL: URL?
    public private(set) var activeRoute: RookEndpointRoute?

    private let session: URLSession
    private let lanFailoverTimeout: TimeInterval
    private let standardTimeout: TimeInterval

    public init(
        config: RookEndpointConfig,
        deviceToken: String? = nil,
        session: URLSession? = nil,
        lanFailoverTimeout: TimeInterval = 4.0,
        standardTimeout: TimeInterval = 20.0
    ) {
        self.config = config
        self.deviceToken = deviceToken
        if let session {
            self.session = session
        } else {
            let configuration = URLSessionConfiguration.default
            configuration.httpShouldSetCookies = false
            configuration.httpCookieAcceptPolicy = .never
            configuration.waitsForConnectivity = false
            self.session = URLSession(configuration: configuration)
        }
        self.lanFailoverTimeout = lanFailoverTimeout
        self.standardTimeout = standardTimeout
    }

    public func updateConfig(_ newConfig: RookEndpointConfig) {
        self.config = newConfig
        self.activeBaseURL = nil
        self.activeRoute = nil
    }

    public func setDeviceToken(_ token: String?) {
        self.deviceToken = token
    }

    public static func makeCommandID() -> String {
        UUID().uuidString.lowercased()
    }

    public static func extractDeviceCookie(from setCookieHeader: String) -> String? {
        for segment in setCookieHeader.split(separator: ";") {
            let trimmed = segment.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.hasPrefix("\(cookieName)=") {
                let value = String(trimmed.dropFirst(cookieName.count + 1)).trimmingCharacters(in: .whitespacesAndNewlines)
                return value.isEmpty ? nil : value
            }
        }
        return nil
    }

    // MARK: - Rook Device Endpoints

    public func pair(code: String, deviceName: String) async throws -> (device: RookDeviceInfo, token: String) {
        let payload: [String: String] = [
            "code": code.trimmingCharacters(in: .whitespacesAndNewlines),
            "name": deviceName.trimmingCharacters(in: .whitespacesAndNewlines),
        ]
        let body = try JSONSerialization.data(withJSONObject: payload)

        let (data, response, _) = try await executeWithFailover(
            path: "/pair",
            method: "POST",
            requiresAuth: false,
            includeOrigin: true,
            contentType: "application/json",
            body: body
        )

        let decoded: RookPairResponse
        do {
            decoded = try JSONDecoder().decode(RookPairResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }

        let token = Self.extractToken(from: response)
        guard let token, !token.isEmpty else {
            throw RookClientError.missingPairingCookie
        }

        self.deviceToken = token
        return (decoded.device, token)
    }

    public func fetchSnapshot() async throws -> RookSnapshot {
        let (data, _, _) = try await executeWithFailover(
            path: "/snapshot",
            method: "GET",
            requiresAuth: true,
            includeOrigin: false
        )
        do {
            return try JSONDecoder().decode(RookSnapshot.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    public func sendAsk(
        text: String,
        commandID: String = RookClient.makeCommandID(),
        voice: Bool = true,
        imageCount: Int = 0
    ) async throws -> RookCommandResponse {
        var payload: [String: Any] = [
            "id": commandID,
            "kind": "ask",
            "text": text,
            "mode": "queue",
            "voice": voice,
        ]
        if imageCount > 0 {
            payload["images"] = imageCount
        }
        let body = try JSONSerialization.data(withJSONObject: payload)

        let (data, _, _) = try await executeWithFailover(
            path: "/command",
            method: "POST",
            requiresAuth: true,
            includeOrigin: true,
            contentType: "application/json",
            body: body
        )
        do {
            return try JSONDecoder().decode(RookCommandResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    public func uploadImage(
        data imageData: Data,
        contentType: String = "image/jpeg",
        label: String? = nil,
        commandID: String
    ) async throws -> RookImageUploadResponse {
        var headers: [String: String] = ["X-Rook-Command": commandID]
        if let label {
            let cleanLabel = label.split(whereSeparator: { $0.isNewline || $0.isWhitespace }).joined(separator: " ")
            if !cleanLabel.isEmpty {
                headers["X-Rook-Image-Label"] = cleanLabel
            }
        }
        let (data, _, _) = try await executeWithFailover(
            path: "/image",
            method: "POST",
            requiresAuth: true,
            includeOrigin: true,
            contentType: contentType,
            extraHeaders: headers,
            body: imageData
        )
        do {
            return try JSONDecoder().decode(RookImageUploadResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    /// Uploads attached images via `POST /image`, then submits `POST /command` (`kind: "ask"`).
    /// Automatically re-uploads all images once if Rook answers `409` (`images` cleared/missing), per docs/thin-clients.md.
    public func shareToRook(
        images: [RookImageAttachment],
        caption: String,
        voice: Bool = true,
        commandID: String = RookClient.makeCommandID()
    ) async throws -> RookCommandResponse {
        let trimmedCaption = caption.trimmingCharacters(in: .whitespacesAndNewlines)
        let prompt = trimmedCaption.isEmpty
            ? (images.isEmpty ? "Shared from iPhone." : "Look at what I shared from iPhone.")
            : trimmedCaption

        guard !images.isEmpty else {
            return try await sendAsk(text: prompt, commandID: commandID, voice: voice)
        }

        func uploadAll() async throws {
            for attachment in images {
                _ = try await uploadImage(
                    data: attachment.data,
                    contentType: attachment.contentType,
                    label: attachment.label,
                    commandID: commandID
                )
            }
        }

        try await uploadAll()
        do {
            return try await sendAsk(text: prompt, commandID: commandID, voice: voice, imageCount: images.count)
        } catch let RookClientError.serverError(statusCode, message)
            where statusCode == 409 && message.lowercased().contains("image") {
            try await uploadAll()
            return try await sendAsk(text: prompt, commandID: commandID, voice: voice, imageCount: images.count)
        }
    }

    public func answerCard(
        cardID: String,
        allow: Bool,
        commandID: String = RookClient.makeCommandID()
    ) async throws -> RookCommandResponse {
        let payload: [String: Any] = [
            "id": commandID,
            "kind": "card",
            "card": cardID,
            "allow": allow,
        ]
        let body = try JSONSerialization.data(withJSONObject: payload)

        let (data, _, _) = try await executeWithFailover(
            path: "/command",
            method: "POST",
            requiresAuth: true,
            includeOrigin: true,
            contentType: "application/json",
            body: body
        )
        do {
            return try JSONDecoder().decode(RookCommandResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    public func sendStop(commandID: String = RookClient.makeCommandID()) async throws -> RookCommandResponse {
        let payload: [String: Any] = [
            "id": commandID,
            "kind": "stop",
        ]
        let body = try JSONSerialization.data(withJSONObject: payload)

        let (data, _, _) = try await executeWithFailover(
            path: "/command",
            method: "POST",
            requiresAuth: true,
            includeOrigin: true,
            contentType: "application/json",
            body: body
        )
        do {
            return try JSONDecoder().decode(RookCommandResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    public func uploadAudio(
        m4aData: Data,
        commandID: String = RookClient.makeCommandID()
    ) async throws -> RookCommandResponse {
        let (data, _, _) = try await executeWithFailover(
            path: "/audio",
            method: "POST",
            requiresAuth: true,
            includeOrigin: true,
            contentType: "audio/mp4",
            extraHeaders: ["X-Rook-Command": commandID],
            body: m4aData
        )
        do {
            return try JSONDecoder().decode(RookCommandResponse.self, from: data)
        } catch {
            throw RookClientError.decodingFailed(error.localizedDescription)
        }
    }

    public func fetchSpeech(id speechID: String) async throws -> Data {
        let (data, _, _) = try await executeWithFailover(
            path: "/speech/\(speechID)",
            queryItems: [URLQueryItem(name: "format", value: "m4a")],
            method: "GET",
            requiresAuth: true,
            includeOrigin: false
        )
        return data
    }

    public func fetchTurnSpeech(turnID: String) async throws -> Data {
        let (data, _, _) = try await executeWithFailover(
            path: "/speech/turn/\(turnID)",
            queryItems: [URLQueryItem(name: "format", value: "m4a")],
            method: "GET",
            requiresAuth: true,
            includeOrigin: false
        )
        return data
    }

    /// Opens an SSE stream against `GET /events?after=<cursor>` with LAN-first → remote failover.
    public nonisolated func streamEvents(after cursor: Int) -> AsyncThrowingStream<RookEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, _) = try await self.openEventStreamWithFailover(after: cursor)
                    var parser = SSEParser()
                    var chunk = Data()
                    chunk.reserveCapacity(1024)

                    for try await byte in bytes {
                        if Task.isCancelled { break }
                        chunk.append(byte)
                        if byte == 0x0A || chunk.count >= 512 {
                            let events = parser.feed(chunk)
                            chunk.removeAll(keepingCapacity: true)
                            for event in events {
                                continuation.yield(event)
                            }
                        }
                    }

                    if !chunk.isEmpty {
                        for event in parser.feed(chunk) {
                            continuation.yield(event)
                        }
                    }
                    continuation.finish()
                } catch {
                    if !Task.isCancelled {
                        continuation.finish(throwing: error)
                    } else {
                        continuation.finish()
                    }
                }
            }

            continuation.onTermination = { _ in
                task.cancel()
            }
        }
    }

    // MARK: - Failover & Request Execution

    private func openEventStreamWithFailover(
        after cursor: Int
    ) async throws -> (URLSession.AsyncBytes, RookEndpointRoute) {
        let candidates = config.taggedCandidates()
        guard !candidates.isEmpty else {
            throw RookClientError.noEndpointsConfigured
        }

        var lastTransportError: Error?
        for (index, candidate) in candidates.enumerated() {
            let hasFallback = index < candidates.count - 1
            let timeout = (candidate.route == .lan && hasFallback) ? lanFailoverTimeout : 60.0
            let request = try buildRequest(
                baseURL: candidate.url,
                path: "/events",
                queryItems: [URLQueryItem(name: "after", value: String(max(0, cursor)))],
                method: "GET",
                requiresAuth: true,
                includeOrigin: false,
                extraHeaders: ["Accept": "text/event-stream"],
                timeout: timeout
            )

            do {
                let (bytes, rawResponse) = try await session.bytes(for: request)
                guard let http = rawResponse as? HTTPURLResponse else {
                    throw RookClientError.unreachable(Self.unreachableMessage(hasRemote: candidates.count > 1))
                }
                if (200..<300).contains(http.statusCode) {
                    self.activeBaseURL = candidate.url
                    self.activeRoute = candidate.route
                    return (bytes, candidate.route)
                }
                if Self.shouldFailover(statusCode: http.statusCode) && hasFallback {
                    continue
                }
                throw Self.mapHTTPError(statusCode: http.statusCode, data: Data())
            } catch let error as RookClientError {
                throw error
            } catch {
                lastTransportError = error
                if hasFallback {
                    continue
                }
            }
        }

        if let err = lastTransportError as? CancellationError {
            throw err
        }
        throw RookClientError.unreachable(Self.unreachableMessage(hasRemote: candidates.count > 1))
    }

    private func executeWithFailover(
        path: String,
        queryItems: [URLQueryItem] = [],
        method: String,
        requiresAuth: Bool,
        includeOrigin: Bool,
        contentType: String? = nil,
        extraHeaders: [String: String] = [:],
        body: Data? = nil
    ) async throws -> (Data, HTTPURLResponse, RookEndpointRoute) {
        let candidates = config.taggedCandidates()
        guard !candidates.isEmpty else {
            throw RookClientError.noEndpointsConfigured
        }

        var lastTransportError: Error?
        for (index, candidate) in candidates.enumerated() {
            let hasFallback = index < candidates.count - 1
            let timeout = (candidate.route == .lan && hasFallback) ? lanFailoverTimeout : standardTimeout
            let request = try buildRequest(
                baseURL: candidate.url,
                path: path,
                queryItems: queryItems,
                method: method,
                requiresAuth: requiresAuth,
                includeOrigin: includeOrigin,
                contentType: contentType,
                extraHeaders: extraHeaders,
                body: body,
                timeout: timeout
            )

            do {
                let (data, rawResponse) = try await session.data(for: request)
                guard let http = rawResponse as? HTTPURLResponse else {
                    throw RookClientError.unreachable(Self.unreachableMessage(hasRemote: candidates.count > 1))
                }
                if (200..<300).contains(http.statusCode) {
                    self.activeBaseURL = candidate.url
                    self.activeRoute = candidate.route
                    return (data, http, candidate.route)
                }
                if Self.shouldFailover(statusCode: http.statusCode) && hasFallback {
                    continue
                }
                throw Self.mapHTTPError(statusCode: http.statusCode, data: data)
            } catch let error as RookClientError {
                throw error
            } catch {
                lastTransportError = error
                if hasFallback {
                    continue
                }
            }
        }

        if let err = lastTransportError as? CancellationError {
            throw err
        }
        throw RookClientError.unreachable(Self.unreachableMessage(hasRemote: candidates.count > 1))
    }

    private func buildRequest(
        baseURL: URL,
        path: String,
        queryItems: [URLQueryItem],
        method: String,
        requiresAuth: Bool,
        includeOrigin: Bool,
        contentType: String? = nil,
        extraHeaders: [String: String] = [:],
        body: Data? = nil,
        timeout: TimeInterval
    ) throws -> URLRequest {
        guard let url = config.endpointURL(base: baseURL, path: path, queryItems: queryItems) else {
            throw RookClientError.invalidURL(baseURL.absoluteString + path)
        }
        if requiresAuth, (deviceToken?.isEmpty ?? true) {
            throw RookClientError.unauthenticated
        }

        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.httpBody = body

        if let contentType {
            request.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        if includeOrigin, let origin = config.originHeader(for: baseURL) {
            request.setValue(origin, forHTTPHeaderField: "Origin")
        }
        if requiresAuth, let token = deviceToken, !token.isEmpty {
            request.setValue("\(Self.cookieName)=\(token)", forHTTPHeaderField: "Cookie")
        }
        for (header, value) in extraHeaders {
            request.setValue(value, forHTTPHeaderField: header)
        }
        return request
    }

    private static func shouldFailover(statusCode: Int) -> Bool {
        statusCode == 502 || statusCode == 503 || statusCode == 504
    }

    private static func mapHTTPError(statusCode: Int, data: Data) -> RookClientError {
        let serverMessage = extractErrorMessage(from: data)
        switch statusCode {
        case 401:
            return .unauthenticated
        case 403:
            return .forbidden(serverMessage ?? "Request was rejected by Rook (403).")
        default:
            return .serverError(
                statusCode: statusCode,
                message: serverMessage ?? "Rook returned HTTP \(statusCode)."
            )
        }
    }

    private static func extractErrorMessage(from data: Data) -> String? {
        guard !data.isEmpty,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let message = json["error"] as? String,
              !message.isEmpty else {
            return nil
        }
        return message
    }

    private static func extractToken(from response: HTTPURLResponse) -> String? {
        for (rawKey, rawValue) in response.allHeaderFields {
            guard let key = rawKey as? String, key.lowercased() == "set-cookie" else { continue }
            if let header = rawValue as? String, let token = extractDeviceCookie(from: header) {
                return token
            }
        }
        if let url = response.url,
           let stringHeaders = response.allHeaderFields as? [String: String] {
            let cookies = HTTPCookie.cookies(withResponseHeaderFields: stringHeaders, for: url)
            if let match = cookies.first(where: { $0.name == cookieName }), !match.value.isEmpty {
                return match.value
            }
        }
        return nil
    }

    private static func unreachableMessage(hasRemote: Bool) -> String {
        if hasRemote {
            return "Cannot reach Rook on your local network or remote VPN. Check your Wi-Fi or reconnect your VPN, then tap Retry."
        }
        return "Cannot reach Rook on your local network. Confirm your Mac is awake on Wi-Fi, or add a remote VPN URL in Settings."
    }
}
