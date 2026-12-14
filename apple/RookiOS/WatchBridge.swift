import Foundation
import RookCore
import WatchConnectivity

/// Bridges Apple Watch requests (`latest`, `ask`, `speech`, and `.m4a` audio file transfers)
/// over the iPhone's active LAN or remote VPN connection to Rook.
@MainActor
final class WatchBridge: NSObject, ObservableObject {
    @Published private(set) var isWatchReachable = false
    @Published private(set) var lastWatchActivity: String?

    private weak var clientProvider: RookClient?
    private var currentConfig = RookEndpointConfig()
    private var currentToken: String?
    private var onWatchExchangeTriggered: (() -> Void)?

    func activate(
        client: RookClient,
        config: RookEndpointConfig,
        token: String?,
        onWatchExchangeTriggered: @escaping () -> Void
    ) {
        self.clientProvider = client
        self.currentConfig = config
        self.currentToken = token
        self.onWatchExchangeTriggered = onWatchExchangeTriggered

        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        session.delegate = self
        session.activate()
    }

    func syncConnectionContext(config: RookEndpointConfig, token: String?, latestSnapshot: RookSnapshot? = nil) {
        self.currentConfig = config
        self.currentToken = token

        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        guard session.activationState == .activated else { return }

        var context: [String: Any] = [
            "lanURL": config.lanBaseURLString,
            "remoteURL": config.remoteBaseURLString,
        ]
        if let token, !token.isEmpty {
            context["token"] = token
        }
        if let latest = latestSnapshot?.latestAnsweredExchange {
            context["latestTurn"] = latest.turn
            context["latestReply"] = latest.displayReply ?? ""
            context["latestPrompt"] = latest.text
        }
        try? session.updateApplicationContext(context)
    }

    private func handleWatchMessage(_ message: [String: Any]) async -> [String: Any] {
        guard let client = clientProvider else {
            return ["ok": false, "error": "iPhone companion is not initialized."]
        }
        let action = message["action"] as? String ?? ""

        switch action {
        case "latest":
            do {
                let snapshot = try await client.fetchSnapshot()
                lastWatchActivity = "Watch synced latest reply"
                let latest = snapshot.latestAnsweredExchange
                return [
                    "ok": true,
                    "state": snapshot.state,
                    "turn": latest?.turn ?? "",
                    "prompt": latest?.text ?? "",
                    "reply": latest?.displayReply ?? "",
                ]
            } catch {
                return ["ok": false, "error": error.localizedDescription]
            }

        case "ask":
            let text = (message["text"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !text.isEmpty else {
                return ["ok": false, "error": "Empty prompt."]
            }
            let commandID = (message["commandID"] as? String) ?? RookClient.makeCommandID()
            do {
                let result = try await client.sendAsk(text: text, commandID: commandID, voice: true)
                lastWatchActivity = "Forwarded Watch ask"
                onWatchExchangeTriggered?()
                return [
                    "ok": result.ok,
                    "turn": result.turn ?? "",
                    "status": result.status ?? "admitted",
                ]
            } catch {
                return ["ok": false, "error": error.localizedDescription]
            }

        case "speech":
            let turnID = (message["turn"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard !turnID.isEmpty else {
                return ["ok": false, "error": "Missing turn id."]
            }
            do {
                let audioData = try await client.fetchTurnSpeech(turnID: turnID)
                lastWatchActivity = "Sent reply audio to Watch"
                return [
                    "ok": true,
                    "turn": turnID,
                    "audioBase64": audioData.base64EncodedString(),
                ]
            } catch {
                return ["ok": false, "error": error.localizedDescription]
            }

        default:
            return ["ok": false, "error": "Unsupported Watch action."]
        }
    }

    private func handleIncomingAudioFile(url: URL, metadata: [String: Any]?) async {
        guard let client = clientProvider else { return }
        guard let audioData = try? Data(contentsOf: url), !audioData.isEmpty else { return }
        let commandID = (metadata?["commandID"] as? String) ?? RookClient.makeCommandID()

        do {
            _ = try await client.uploadAudio(m4aData: audioData, commandID: commandID)
            lastWatchActivity = "Uploaded Watch voice prompt"
            onWatchExchangeTriggered?()
        } catch {
            lastWatchActivity = "Watch audio upload failed: \(error.localizedDescription)"
        }
    }
}

extension WatchBridge: WCSessionDelegate {
    nonisolated func session(
        _ session: WCSession,
        activationDidCompleteWith activationState: WCSessionActivationState,
        error: Error?
    ) {
        let reachable = session.isReachable
        Task { @MainActor [weak self] in
            guard let self else { return }
            self.isWatchReachable = reachable
            if activationState == .activated {
                self.syncConnectionContext(config: self.currentConfig, token: self.currentToken)
            }
        }
    }

    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}

    nonisolated func sessionDidDeactivate(_ session: WCSession) {
        session.activate()
    }

    nonisolated func sessionReachabilityDidChange(_ session: WCSession) {
        let reachable = session.isReachable
        Task { @MainActor [weak self] in
            self?.isWatchReachable = reachable
        }
    }

    nonisolated func session(
        _ session: WCSession,
        didReceiveMessage message: [String: Any],
        replyHandler: @escaping ([String: Any]) -> Void
    ) {
        // Bridge replyHandler across MainActor safely.
        let sendReply: @Sendable ([String: Any]) -> Void = { reply in
            replyHandler(reply)
        }
        Task { @MainActor [weak self] in
            guard let self else {
                sendReply(["ok": false, "error": "Companion unavailable."])
                return
            }
            let response = await self.handleWatchMessage(message)
            sendReply(response)
        }
    }

    nonisolated func session(_ session: WCSession, didReceive file: WCSessionFile) {
        // Copy file before returning because WatchConnectivity deletes the source temp file after this callback.
        let copyURL = FileManager.default.temporaryDirectory
            .appendingPathComponent("watch-audio-\(UUID().uuidString).m4a")
        let copied = (try? FileManager.default.copyItem(at: file.fileURL, to: copyURL)) != nil
        let metadata = file.metadata
        guard copied else { return }

        Task { @MainActor [weak self] in
            defer { try? FileManager.default.removeItem(at: copyURL) }
            await self?.handleIncomingAudioFile(url: copyURL, metadata: metadata)
        }
    }
}
