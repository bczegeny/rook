import Foundation
import RookCore
import WatchConnectivity

/// Sends requests directly over home LAN when reachable, automatically falling back to
/// proxying via iPhone (`WCSession.sendMessage` / `WCSession.transferFile`) over the phone's LAN/VPN link.
@MainActor
final class PhoneProxy: NSObject, ObservableObject {
    @Published private(set) var latestReply = "Tap Talk or Dictate to ask Rook."
    @Published private(set) var latestTurnID: String?
    @Published private(set) var statusText = "Ready"
    @Published private(set) var transportLabel = "iPhone"
    @Published private(set) var isBusy = false

    private let tokenStore: RookTokenStore
    private let directClient: RookClient
    private var directConfig: RookEndpointConfig
    private var deviceToken: String?

    private enum DefaultsKey {
        static let lanURL = "rook.watch.lanURL"
        static let remoteURL = "rook.watch.remoteURL"
    }

    init(tokenStore: RookTokenStore = KeychainTokenStore(service: "com.rook.companion.watch.token")) {
        self.tokenStore = tokenStore
        let defaults = UserDefaults.standard
        let lan = defaults.string(forKey: DefaultsKey.lanURL) ?? ""
        let remote = defaults.string(forKey: DefaultsKey.remoteURL) ?? ""
        self.directConfig = RookEndpointConfig(lanBaseURLString: lan, remoteBaseURLString: remote)
        self.deviceToken = tokenStore.loadToken()
        self.directClient = RookClient(
            config: RookEndpointConfig(lanBaseURLString: lan, remoteBaseURLString: ""),
            deviceToken: deviceToken,
            lanFailoverTimeout: 2.5,
            standardTimeout: 6.0
        )
        super.init()

        if WCSession.isSupported() {
            let session = WCSession.default
            session.delegate = self
            session.activate()
        }
    }

    private var canTryDirectLAN: Bool {
        guard let token = deviceToken, !token.isEmpty else { return false }
        return RookEndpointConfig.normalizedURL(from: directConfig.lanBaseURLString) != nil
    }

    func refreshLatest() async {
        isBusy = true
        defer { isBusy = false }

        if canTryDirectLAN {
            do {
                let snapshot = try await directClient.fetchSnapshot()
                transportLabel = "LAN"
                statusText = snapshot.state.capitalized
                if let answered = snapshot.latestAnsweredExchange {
                    latestTurnID = answered.turn
                    latestReply = answered.displayReply ?? latestReply
                }
                return
            } catch {
                // Fall back to iPhone proxy when off home LAN.
            }
        }

        do {
            let reply = try await sendPhoneMessage(["action": "latest"])
            transportLabel = "iPhone"
            if let ok = reply["ok"] as? Bool, ok {
                if let state = reply["state"] as? String, !state.isEmpty {
                    statusText = state.capitalized
                }
                if let turn = reply["turn"] as? String, !turn.isEmpty {
                    latestTurnID = turn
                }
                if let text = reply["reply"] as? String, !text.isEmpty {
                    latestReply = text
                }
            } else {
                statusText = (reply["error"] as? String) ?? "Open Rook on iPhone"
            }
        } catch {
            transportLabel = "Offline"
            statusText = error.localizedDescription
        }
    }

    func sendAsk(text: String) async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }

        isBusy = true
        statusText = "Sending…"
        defer { isBusy = false }

        let commandID = RookClient.makeCommandID()

        if canTryDirectLAN {
            do {
                let response = try await directClient.sendAsk(text: trimmed, commandID: commandID, voice: true)
                transportLabel = "LAN"
                latestTurnID = response.turn ?? latestTurnID
                statusText = "Sent to Rook"
                await pollForReply(afterDelaySeconds: 2.0)
                return
            } catch {
                // Fall back to iPhone proxy.
            }
        }

        do {
            let reply = try await sendPhoneMessage([
                "action": "ask",
                "text": trimmed,
                "commandID": commandID,
            ])
            transportLabel = "iPhone"
            if let ok = reply["ok"] as? Bool, ok {
                if let turn = reply["turn"] as? String, !turn.isEmpty {
                    latestTurnID = turn
                }
                statusText = "Sent via iPhone"
                await pollForReply(afterDelaySeconds: 2.0)
            } else {
                statusText = (reply["error"] as? String) ?? "Could not send"
            }
        } catch {
            transportLabel = "Offline"
            statusText = error.localizedDescription
        }
    }

    func sendRecordedAudio(fileURL: URL) async {
        isBusy = true
        statusText = "Uploading voice…"
        defer { isBusy = false }

        let commandID = RookClient.makeCommandID()

        if canTryDirectLAN, let data = try? Data(contentsOf: fileURL), !data.isEmpty {
            do {
                let response = try await directClient.uploadAudio(m4aData: data, commandID: commandID)
                try? FileManager.default.removeItem(at: fileURL)
                transportLabel = "LAN"
                latestTurnID = response.turn ?? latestTurnID
                statusText = "Hearing…"
                await pollForReply(afterDelaySeconds: 2.5)
                return
            } catch {
                // Fall back to WatchConnectivity file transfer via iPhone.
            }
        }

        guard WCSession.isSupported() else {
            try? FileManager.default.removeItem(at: fileURL)
            statusText = "WatchConnectivity unavailable"
            return
        }

        let session = WCSession.default
        guard session.activationState == .activated else {
            try? FileManager.default.removeItem(at: fileURL)
            statusText = "Open Rook on iPhone to pair"
            return
        }

        session.transferFile(fileURL, metadata: ["commandID": commandID])
        transportLabel = "iPhone"
        statusText = "Sent to iPhone"
    }

    func fetchLatestReplyAudio() async throws -> Data {
        guard let turnID = latestTurnID, !turnID.isEmpty else {
            throw NSError(
                domain: "RookWatch",
                code: 2,
                userInfo: [NSLocalizedDescriptionKey: "No reply audio available yet."]
            )
        }

        if canTryDirectLAN {
            if let data = try? await directClient.fetchTurnSpeech(turnID: turnID), !data.isEmpty {
                transportLabel = "LAN"
                return data
            }
        }

        let reply = try await sendPhoneMessage([
            "action": "speech",
            "turn": turnID,
        ])
        transportLabel = "iPhone"
        if let ok = reply["ok"] as? Bool, ok,
           let base64 = reply["audioBase64"] as? String,
           let data = Data(base64Encoded: base64),
           !data.isEmpty {
            return data
        }
        let message = (reply["error"] as? String) ?? "Reply audio unavailable."
        throw NSError(
            domain: "RookWatch",
            code: 3,
            userInfo: [NSLocalizedDescriptionKey: message]
        )
    }

    // MARK: - Private Helpers

    private func pollForReply(afterDelaySeconds seconds: Double) async {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        await refreshLatest()
    }

    private func sendPhoneMessage(_ payload: [String: Any]) async throws -> [String: Any] {
        guard WCSession.isSupported() else {
            throw NSError(
                domain: "RookWatch",
                code: 10,
                userInfo: [NSLocalizedDescriptionKey: "iPhone bridge unavailable."]
            )
        }
        let session = WCSession.default
        guard session.activationState == .activated, session.isReachable else {
            throw NSError(
                domain: "RookWatch",
                code: 11,
                userInfo: [NSLocalizedDescriptionKey: "iPhone not reachable. Check LAN Wi-Fi or open Rook on iPhone."]
            )
        }

        return try await withCheckedThrowingContinuation { continuation in
            session.sendMessage(
                payload,
                replyHandler: { reply in
                    continuation.resume(returning: reply)
                },
                errorHandler: { error in
                    continuation.resume(throwing: error)
                }
            )
        }
    }

    private func applyContext(_ context: [String: Any]) {
        let lan = (context["lanURL"] as? String) ?? directConfig.lanBaseURLString
        let remote = (context["remoteURL"] as? String) ?? directConfig.remoteBaseURLString
        directConfig = RookEndpointConfig(lanBaseURLString: lan, remoteBaseURLString: remote)

        let defaults = UserDefaults.standard
        defaults.set(lan, forKey: DefaultsKey.lanURL)
        defaults.set(remote, forKey: DefaultsKey.remoteURL)

        if let token = context["token"] as? String, !token.isEmpty {
            deviceToken = token
            try? tokenStore.saveToken(token)
        }
        if let turn = context["latestTurn"] as? String, !turn.isEmpty {
            latestTurnID = turn
        }
        if let reply = context["latestReply"] as? String, !reply.isEmpty {
            latestReply = reply
        }

        let lanOnlyConfig = RookEndpointConfig(lanBaseURLString: lan, remoteBaseURLString: "")
        let tokenSnapshot = deviceToken
        Task {
            await directClient.updateConfig(lanOnlyConfig)
            await directClient.setDeviceToken(tokenSnapshot)
        }
    }
}

extension PhoneProxy: WCSessionDelegate {
    nonisolated func session(
        _ session: WCSession,
        activationDidCompleteWith activationState: WCSessionActivationState,
        error: Error?
    ) {
        let context = session.receivedApplicationContext
        Task { @MainActor [weak self] in
            if !context.isEmpty {
                self?.applyContext(context)
            }
        }
    }

    nonisolated func session(_ session: WCSession, didReceiveApplicationContext applicationContext: [String: Any]) {
        Task { @MainActor [weak self] in
            self?.applyContext(applicationContext)
        }
    }

    nonisolated func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        try? FileManager.default.removeItem(at: fileTransfer.file.fileURL)
        let failedMessage = error?.localizedDescription
        Task { @MainActor [weak self] in
            guard let self else { return }
            if let failedMessage {
                self.statusText = "Transfer failed: \(failedMessage)"
            } else {
                self.statusText = "Delivered to iPhone"
                await self.pollForReply(afterDelaySeconds: 2.5)
            }
        }
    }
}
