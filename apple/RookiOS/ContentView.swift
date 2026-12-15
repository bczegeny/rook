import Combine
import PhotosUI
import RookCore
import SwiftUI
import UIKit

// MARK: - Rook Editorial Palette (matching phone/app.css)

private enum RookPalette {
    static let obsidian = Color(red: 11.0 / 255.0, green: 12.0 / 255.0, blue: 15.0 / 255.0)       // #0B0C0F
    static let surface = Color(red: 19.0 / 255.0, green: 20.0 / 255.0, blue: 25.0 / 255.0)        // #131419
    static let composerFill = Color(red: 22.0 / 255.0, green: 23.0 / 255.0, blue: 29.0 / 255.0)   // #16171D
    static let ivory = Color(red: 243.0 / 255.0, green: 237.0 / 255.0, blue: 224.0 / 255.0)       // #F3EDE0
    static let paleGold = Color(red: 234.0 / 255.0, green: 217.0 / 255.0, blue: 178.0 / 255.0)    // #EAD9B2
    static let amber = Color(red: 228.0 / 255.0, green: 168.0 / 255.0, blue: 59.0 / 255.0)        // #E4A83B
    static let mutedGold = Color(red: 178.0 / 255.0, green: 151.0 / 255.0, blue: 97.0 / 255.0)    // #B29761
    static let dim = Color(red: 146.0 / 255.0, green: 141.0 / 255.0, blue: 135.0 / 255.0)         // #928D87
    static let hairline = amber.opacity(0.16)
    static let edge = amber.opacity(0.30)
    static let emerald = Color(red: 92.0 / 255.0, green: 204.0 / 255.0, blue: 132.0 / 255.0)
    static let garnet = Color(red: 214.0 / 255.0, green: 102.0 / 255.0, blue: 92.0 / 255.0)
}

@MainActor
final class RookCompanionViewModel: ObservableObject {
    @Published var lanURLInput: String
    @Published var remoteURLInput: String
    @Published var pairingCodeInput = ""
    @Published var deviceNameInput: String
    @Published var textDraft = ""
    @Published var voiceRepliesEnabled: Bool {
        didSet {
            if voiceRepliesEnabled != oldValue {
                UserDefaults.standard.set(voiceRepliesEnabled, forKey: DefaultsKey.voiceReplies)
            }
        }
    }

    @Published private(set) var isPaired = false
    @Published private(set) var isPairing = false
    @Published private(set) var isSending = false
    @Published private(set) var rookState = "ready"
    @Published private(set) var activeRoute: RookEndpointRoute?
    @Published private(set) var exchanges: [RookExchange] = []
    @Published private(set) var liveDraftText: String?
    @Published private(set) var liveDraftTurn: String?
    @Published private(set) var activeCard: RookCard?
    @Published private(set) var latestActivityLabel: String?
    @Published private(set) var pendingImages: [RookImageAttachment] = []
    @Published private(set) var unreachableBanner: String?
    @Published private(set) var statusBanner: String?
    @Published var showSettingsSheet = false

    let busyMonitor: BusyMonitor
    let audioController: AudioController
    let proximityBeacon: ProximityBeacon
    let watchBridge: WatchBridge
    let notificationHelper: NotificationHelper
    let liveActivityManager: LiveActivityManager
    let bonjourBrowser: BonjourBrowser

    private let tokenStore: RookTokenStore
    private let client: RookClient
    private var lastCursor = 0
    private var sseTask: Task<Void, Never>?
    private var cancellables: Set<AnyCancellable> = []

    private var seededInitialSnapshot = false
    private var playedTurnIDs: Set<String> = []
    private var inFlightSpeechTurns: Set<String> = []
    private var speechStreamTurns: Set<String> = []
    private var playedSpeechIDs: Set<String> = []
    private var notifiedTurns: Set<String> = []

    private enum DefaultsKey {
        static let lanURL = "rook.config.lanURL"
        static let remoteURL = "rook.config.remoteURL"
        static let deviceName = "rook.config.deviceName"
        static let voiceReplies = "rook.config.voiceRepliesEnabled"
        static let playedTurns = "rook.playedTurnIDs"
    }

    init(tokenStore: RookTokenStore = KeychainTokenStore()) {
        self.tokenStore = tokenStore
        let defaults = UserDefaults.standard
        let savedLAN = defaults.string(forKey: DefaultsKey.lanURL) ?? ""
        let savedRemote = defaults.string(forKey: DefaultsKey.remoteURL) ?? ""
        let savedName = defaults.string(forKey: DefaultsKey.deviceName) ?? UIDevice.current.name
        let savedVoice = defaults.object(forKey: DefaultsKey.voiceReplies) as? Bool ?? true
        if let savedPlayed = defaults.stringArray(forKey: DefaultsKey.playedTurns) {
            self.playedTurnIDs = Set(savedPlayed)
        }

        self.lanURLInput = savedLAN
        self.remoteURLInput = savedRemote
        self.deviceNameInput = savedName
        self.voiceRepliesEnabled = savedVoice

        let config = RookEndpointConfig(lanBaseURLString: savedLAN, remoteBaseURLString: savedRemote)
        let savedToken = tokenStore.loadToken()

        self.client = RookClient(config: config, deviceToken: savedToken)
        self.busyMonitor = BusyMonitor()
        self.audioController = AudioController(busyMonitor: busyMonitor)
        self.proximityBeacon = ProximityBeacon()
        self.watchBridge = WatchBridge()
        self.notificationHelper = NotificationHelper()
        self.liveActivityManager = LiveActivityManager()
        self.bonjourBrowser = BonjourBrowser()
        self.isPaired = (savedToken?.isEmpty == false) && !config.candidateBaseURLs().isEmpty

        bonjourBrowser.onServicesChanged = { [weak self] services in
            self?.handleBonjourServicesUpdated(services)
        }
        bonjourBrowser.start()

        notificationHelper.onOpenTurn = { [weak self] turnId in
            Task { @MainActor in
                await self?.handleNotificationTap(turnId: turnId)
            }
        }

        watchBridge.activate(client: client, config: config, token: savedToken) { [weak self] in
            Task { @MainActor in
                await self?.refreshSnapshot()
            }
        }

        // Forward nested ObservableObject changes so the presence orb and controls update immediately.
        audioController.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        busyMonitor.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        proximityBeacon.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        notificationHelper.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        liveActivityManager.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)
        bonjourBrowser.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &cancellables)

        if isPaired {
            Task { await notificationHelper.requestPermission() }
            startLiveSync()
        }
    }

    /// Editorial transcript items with internal silent `PASS` turns filtered out (matching Rook's PWA).
    var visibleExchanges: [RookExchange] {
        exchanges.filter { !$0.isSilentPass }
    }

    var orbMood: RookOrbMood {
        if audioController.isRecording {
            return .listening
        }
        let state = rookState.lowercased()
        if audioController.isPlaying || state == "speaking" {
            return .speaking
        }
        let thinkingStates: Set<String> = [
            "thinking", "transcribing", "working", "running",
            "searching", "reading", "editing", "waiting", "sending", "launching",
        ]
        if isSending
            || thinkingStates.contains(state)
            || (liveDraftText?.isEmpty == false)
            || exchanges.last?.isInFlight == true {
            return .thinking
        }
        if activeRoute == nil {
            return .disconnected
        }
        return .resting
    }

    var currentConfig: RookEndpointConfig {
        RookEndpointConfig(lanBaseURLString: lanURLInput, remoteBaseURLString: remoteURLInput)
    }

    func setBackgroundUpdatesEnabled(_ enabled: Bool) {
        audioController.backgroundUpdatesEnabled = enabled
        if enabled {
            Task { await notificationHelper.requestPermission() }
        }
    }

    func handleScenePhaseChange(_ phase: ScenePhase) {
        switch phase {
        case .active:
            busyMonitor.refresh()
            audioController.ensureBackgroundKeepaliveIfEnabled()
            if isPaired {
                Task { await refreshSnapshot() }
            }
        case .background:
            audioController.ensureBackgroundKeepaliveIfEnabled()
        case .inactive:
            break
        @unknown default:
            break
        }
    }

    func saveEndpointsAndReconnect() async {
        persistConfig()
        let config = currentConfig
        await client.updateConfig(config)
        watchBridge.syncConnectionContext(config: config, token: tokenStore.loadToken())
        unreachableBanner = nil
        if isPaired {
            restartLiveSync()
        }
    }

    func pairDevice() async {
        let code = pairingCodeInput.trimmingCharacters(in: .whitespacesAndNewlines)
        let name = deviceNameInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !code.isEmpty else {
            statusBanner = "Enter the 6-character pairing code shown by Rook."
            return
        }
        guard !name.isEmpty else {
            statusBanner = "Give this phone a device name."
            return
        }

        persistConfig()
        let config = currentConfig
        await client.updateConfig(config)

        isPairing = true
        statusBanner = nil
        unreachableBanner = nil
        defer { isPairing = false }

        do {
            let (_, token) = try await client.pair(code: code, deviceName: name)
            try tokenStore.saveToken(token)
            pairingCodeInput = ""
            seededInitialSnapshot = false
            isPaired = true
            watchBridge.syncConnectionContext(config: config, token: token)
            await notificationHelper.requestPermission()
            restartLiveSync()
        } catch let error as RookClientError {
            handleClientError(error)
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    func unpairDevice() async {
        sseTask?.cancel()
        sseTask = nil
        audioController.backgroundUpdatesEnabled = false
        audioController.stopPlayback(clearQueue: true)
        tokenStore.clearToken()
        await client.setDeviceToken(nil)
        isPaired = false
        seededInitialSnapshot = false
        exchanges = []
        playedTurnIDs.removeAll()
        inFlightSpeechTurns.removeAll()
        playedSpeechIDs.removeAll()
        notifiedTurns.removeAll()
        activeCard = nil
        latestActivityLabel = nil
        pendingImages.removeAll()
        liveActivityManager.endImmediately()
        activeRoute = nil
        unreachableBanner = nil
        statusBanner = "Unpaired from Rook."
    }

    func refreshSnapshot() async {
        guard isPaired else { return }
        do {
            let snapshot = try await client.fetchSnapshot()
            apply(snapshot: snapshot)
            activeRoute = await client.activeRoute
            unreachableBanner = nil
            watchBridge.syncConnectionContext(
                config: currentConfig,
                token: tokenStore.loadToken(),
                latestSnapshot: snapshot
            )
        } catch let error as RookClientError {
            handleClientError(error)
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    func sendTextPrompt() async {
        let prompt = textDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        let imagesToSend = pendingImages
        guard !prompt.isEmpty || !imagesToSend.isEmpty else { return }
        textDraft = ""
        pendingImages = []
        isSending = true
        defer { isSending = false }

        do {
            let wantVoice = audioController.backgroundUpdatesEnabled || voiceRepliesEnabled
            if imagesToSend.isEmpty {
                _ = try await client.sendAsk(text: prompt, voice: wantVoice)
            } else {
                _ = try await client.shareToRook(images: imagesToSend, caption: prompt, voice: wantVoice)
            }
            unreachableBanner = nil
            statusBanner = nil
            await refreshSnapshot()
        } catch let error as RookClientError {
            textDraft = prompt
            pendingImages = imagesToSend
            handleClientError(error)
        } catch {
            textDraft = prompt
            pendingImages = imagesToSend
            statusBanner = error.localizedDescription
        }
    }

    func addPickedPhotos(_ items: [PhotosPickerItem]) async {
        guard !items.isEmpty else { return }
        for item in items {
            if pendingImages.count >= 4 {
                statusBanner = "Up to 4 images per message."
                break
            }
            if let data = try? await item.loadTransferable(type: Data.self),
               let attachment = ShareToRookIntent.prepareImageAttachment(data: data, filename: "a photo") {
                pendingImages.append(attachment)
            }
        }
    }

    func removePendingImage(at index: Int) {
        guard pendingImages.indices.contains(index) else { return }
        pendingImages.remove(at: index)
    }

    func answerActiveCard(allow: Bool) async {
        guard let card = activeCard, !card.desk else { return }
        do {
            _ = try await client.answerCard(cardID: card.id, allow: allow)
            activeCard = nil
            syncLiveActivity()
            await refreshSnapshot()
        } catch let error as RookClientError {
            if case .serverError(let code, _) = error, code == 409 {
                activeCard = nil
                syncLiveActivity()
                statusBanner = "That approval card was already resolved."
            } else {
                handleClientError(error)
            }
        } catch {
            statusBanner = error.localizedDescription
        }
    }

    func applyDiscoveredService(_ service: RookBonjourService) {
        lanURLInput = service.baseURLString
        if isPaired {
            Task {
                await saveEndpointsAndReconnect()
                statusBanner = "Connected to \(service.name) over local Wi-Fi."
            }
        }
    }

    func handleIncomingURL(_ url: URL) {
        guard url.scheme?.lowercased() == "rook" else { return }
        if url.host?.lowercased() == "share",
           let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
           let sharedText = components.queryItems?.first(where: { $0.name == "text" })?.value?
               .trimmingCharacters(in: .whitespacesAndNewlines),
           !sharedText.isEmpty {
            textDraft = sharedText
            statusBanner = "Ready to send shared text to Rook."
        }
    }

    private func handleBonjourServicesUpdated(_ services: [RookBonjourService]) {
        guard let first = services.first else { return }
        if !isPaired {
            if lanURLInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                lanURLInput = first.baseURLString
            }
            return
        }
        // If paired and currently unreachable on home Wi-Fi, automatically refresh the LAN endpoint.
        let currentLAN = lanURLInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if unreachableBanner != nil && currentLAN != first.baseURLString {
            lanURLInput = first.baseURLString
            Task {
                await saveEndpointsAndReconnect()
                statusBanner = "Updated local Rook address via Bonjour (\(first.host))."
            }
        }
    }

    private func syncLiveActivity() {
        liveActivityManager.sync(
            rookState: rookState,
            activityLabel: latestActivityLabel,
            card: activeCard,
            draftText: liveDraftText
        )
    }

    func togglePushToTalk() async {
        if audioController.isRecording {
            guard let m4aData = audioController.stopRecording(), !m4aData.isEmpty else {
                statusBanner = "Recording was empty."
                return
            }
            isSending = true
            defer { isSending = false }
            do {
                _ = try await client.uploadAudio(m4aData: m4aData)
                unreachableBanner = nil
                statusBanner = nil
                await refreshSnapshot()
            } catch let error as RookClientError {
                handleClientError(error)
            } catch {
                statusBanner = error.localizedDescription
            }
        } else {
            // If Rook is speaking, interrupt playback immediately before starting to record.
            if audioController.isPlaying {
                audioController.stopPlayback(clearQueue: true, restoreKeepalive: false)
            }
            let granted = await audioController.requestMicrophonePermission()
            guard granted else {
                statusBanner = "Microphone permission is required for push-to-talk."
                return
            }
            do {
                try audioController.startRecording()
                statusBanner = nil
            } catch {
                statusBanner = error.localizedDescription
            }
        }
    }

    func toggleReplyAudio(for exchange: RookExchange) async {
        if audioController.isPlaying && audioController.playingTurnID == exchange.turn {
            audioController.stopPlayback(clearQueue: true)
            return
        }
        await playReplyAudio(forTurnID: exchange.turn, preview: exchange.spokenPreview ?? exchange.text)
    }

    private func markTurnPlayed(_ turnID: String) {
        guard !turnID.isEmpty else { return }
        if playedTurnIDs.insert(turnID).inserted {
            var stored = UserDefaults.standard.stringArray(forKey: DefaultsKey.playedTurns) ?? []
            stored.append(turnID)
            if stored.count > 200 {
                stored = Array(stored.suffix(200))
                playedTurnIDs = Set(stored)
            }
            UserDefaults.standard.set(stored, forKey: DefaultsKey.playedTurns)
        }
    }

    func playReplyAudio(forTurnID turnID: String, preview: String? = nil) async {
        do {
            let data = try await client.fetchTurnSpeech(turnID: turnID)
            markTurnPlayed(turnID)
            audioController.playNow(
                data: data,
                turnID: turnID,
                title: "Rook · Speaking",
                subtitle: preview ?? "Rook"
            )
        } catch let error as RookClientError {
            handleClientError(error)
        } catch {
            statusBanner = "Could not load reply audio: \(error.localizedDescription)"
        }
    }

    func handleNotificationTap(turnId: String) async {
        guard isPaired, !turnId.isEmpty else { return }
        await refreshSnapshot()
        // Never replay a turn that already played (even across app restarts) or if the app is still backgrounded.
        guard UIApplication.shared.applicationState != .background,
              !playedTurnIDs.contains(turnId),
              !speechStreamTurns.contains(turnId),
              !inFlightSpeechTurns.contains(turnId),
              !audioController.isPlaying else {
            return
        }
        let preview = exchanges.first(where: { $0.turn == turnId })?.spokenPreview
        await playReplyAudio(forTurnID: turnId, preview: preview)
    }

    func retryConnection() async {
        unreachableBanner = nil
        statusBanner = nil
        restartLiveSync()
    }

    // MARK: - Live Sync & SSE

    private func restartLiveSync() {
        sseTask?.cancel()
        startLiveSync()
    }

    private func startLiveSync() {
        sseTask?.cancel()
        sseTask = Task { [weak self] in
            guard let self else { return }
            while !Task.isCancelled && self.isPaired {
                await self.refreshSnapshot()
                guard !Task.isCancelled && self.isPaired else { break }

                do {
                    let stream = self.client.streamEvents(after: self.lastCursor)
                    for try await event in stream {
                        if Task.isCancelled { break }
                        await self.handleSSEEvent(event)
                    }
                } catch let error as RookClientError {
                    self.handleClientError(error)
                    if error == .unauthenticated {
                        break
                    }
                } catch {
                    if !Task.isCancelled {
                        self.unreachableBanner = "Connection to Rook interrupted. Check Wi-Fi or VPN, then tap Retry."
                    }
                }

                try? await Task.sleep(nanoseconds: 2_500_000_000)
            }
        }
    }

    private func handleSSEEvent(_ event: RookEvent) async {
        if let id = event.id {
            lastCursor = max(lastCursor, id)
        }
        activeRoute = await client.activeRoute
        unreachableBanner = nil

        switch event.event {
        case "snapshot":
            await refreshSnapshot()

        case "state":
            if let payload = event.decodePayload(RookStateEventPayload.self) {
                rookState = payload.state
                if payload.state == "ready" || payload.state == "hidden" || payload.state == "dark" {
                    latestActivityLabel = nil
                }
                syncLiveActivity()
            }

        case "activity":
            if let payload = event.decodePayload(RookActivityLine.self) {
                latestActivityLabel = payload.label
                syncLiveActivity()
            }

        case "card":
            if let payload = event.decodePayload(RookCardEventPayload.self) {
                activeCard = payload.asCard
                syncLiveActivity()
            }

        case "draft":
            if let payload = event.decodePayload(RookDraftEventPayload.self) {
                liveDraftTurn = payload.turn
                liveDraftText = payload.text
                syncLiveActivity()
            }

        case "request":
            if let payload = event.decodePayload(RookRequestEventPayload.self) {
                if payload.turn == liveDraftTurn && (payload.state == "answered" || payload.state == "closed") {
                    liveDraftTurn = nil
                    liveDraftText = nil
                }
                let exchange = upsertExchange(from: payload)
                if (payload.state == "answered" || payload.state == "closed"),
                   exchange.shouldAutoDeliverOnPhone(route: payload.route),
                   let preview = exchange.spokenPreview {
                    await deliverReplyUpdate(turnID: exchange.turn, preview: preview)
                }
            }

        case "speech":
            guard let payload = event.decodePayload(RookSpeechEventPayload.self),
                  !playedSpeechIDs.contains(payload.id) else {
                return
            }
            // If full-turn playback already ran (or is in flight) via `request`, do not replay chunks twice.
            if !speechStreamTurns.contains(payload.turn)
                && (playedTurnIDs.contains(payload.turn) || inFlightSpeechTurns.contains(payload.turn)) {
                playedSpeechIDs.insert(payload.id)
                return
            }
            speechStreamTurns.insert(payload.turn)
            playedSpeechIDs.insert(payload.id)
            markTurnPlayed(payload.turn)

            let isActive = UIApplication.shared.applicationState == .active
            let willPlayAudio = audioController.backgroundUpdatesEnabled || (isActive && voiceRepliesEnabled)
            let preview = payload.text?.trimmingCharacters(in: .whitespacesAndNewlines)
            if let preview, !preview.isEmpty, !notifiedTurns.contains(payload.turn) {
                if notificationHelper.postUpdate(turnId: payload.turn, title: "Rook", body: preview, silent: willPlayAudio) {
                    notifiedTurns.insert(payload.turn)
                }
            }

            guard willPlayAudio else {
                return
            }

            busyMonitor.refresh()
            if let audioData = try? await client.fetchSpeech(id: payload.id) {
                if audioController.backgroundUpdatesEnabled || busyMonitor.isBusy {
                    audioController.enqueueBackgroundClip(
                        id: payload.id,
                        turnID: payload.turn,
                        data: audioData,
                        title: "Rook · Speaking",
                        subtitle: preview
                    )
                } else {
                    audioController.playNow(
                        data: audioData,
                        turnID: payload.turn,
                        title: "Rook · Speaking",
                        subtitle: preview
                    )
                }
            }

        case "notice":
            if let payload = event.decodePayload(RookNoticeEventPayload.self),
               let body = payload.displayBody {
                let route = payload.route?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                guard route != "desktop" else { return }
                let turnID = payload.turn
                if let turnID, !turnID.isEmpty {
                    await deliverReplyUpdate(turnID: turnID, preview: body)
                } else {
                    notificationHelper.postUpdate(turnId: nil, title: "Rook", body: body)
                }
            }

        default:
            break
        }
    }

    private func deliverReplyUpdate(turnID: String, preview: String) async {
        let isActive = UIApplication.shared.applicationState == .active
        let willPlayAudio = audioController.backgroundUpdatesEnabled || (isActive && voiceRepliesEnabled)
        // Always post a native Lock Screen & Apple Watch notification banner when backgrounded/locked.
        // Keep it silent when Rook is already playing the reply aloud so the chime never interrupts speech.
        if !notifiedTurns.contains(turnID) {
            if notificationHelper.postUpdate(turnId: turnID, title: "Rook", body: preview, silent: willPlayAudio) {
                notifiedTurns.insert(turnID)
            }
        }

        guard !speechStreamTurns.contains(turnID),
              !playedTurnIDs.contains(turnID),
              !inFlightSpeechTurns.contains(turnID) else { return }

        guard willPlayAudio else {
            return
        }

        inFlightSpeechTurns.insert(turnID)
        defer { inFlightSpeechTurns.remove(turnID) }

        busyMonitor.refresh()
        guard let audioData = try? await client.fetchTurnSpeech(turnID: turnID) else {
            return
        }

        markTurnPlayed(turnID)
        if audioController.backgroundUpdatesEnabled || busyMonitor.isBusy {
            // Plays immediately when idle, or holds cleanly while on a call / HFP / other audio.
            audioController.enqueueBackgroundClip(
                id: "turn-\(turnID)",
                turnID: turnID,
                data: audioData,
                title: "Rook · Speaking",
                subtitle: preview
            )
        } else {
            audioController.playNow(
                data: audioData,
                turnID: turnID,
                title: "Rook · Speaking",
                subtitle: preview
            )
        }
    }

    private func apply(snapshot: RookSnapshot) {
        lastCursor = max(lastCursor, snapshot.cursor)
        rookState = snapshot.state
        if !snapshot.requests.isEmpty || exchanges.isEmpty {
            exchanges = snapshot.requests
        }
        activeCard = snapshot.card
        latestActivityLabel = snapshot.activity.last?.label
        syncLiveActivity()

        if !seededInitialSnapshot {
            seededInitialSnapshot = true
            for exchange in snapshot.requests where exchange.isAnswered {
                playedTurnIDs.insert(exchange.turn)
                notifiedTurns.insert(exchange.turn)
            }
        }
    }

    @discardableResult
    private func upsertExchange(from payload: RookRequestEventPayload) -> RookExchange {
        if let index = exchanges.firstIndex(where: { $0.turn == payload.turn }) {
            let existing = exchanges[index]
            let updated = RookExchange(
                turn: existing.turn,
                source: payload.source ?? existing.source,
                client: payload.client ?? existing.client,
                text: (payload.text?.isEmpty == false) ? payload.text! : existing.text,
                state: payload.state,
                answer: payload.answer ?? existing.answer,
                at: existing.at
            )
            exchanges[index] = updated
            return updated
        } else {
            let entry = RookExchange(
                turn: payload.turn,
                source: payload.source ?? "spoken",
                client: payload.client ?? "",
                text: payload.text ?? "",
                state: payload.state,
                answer: payload.answer,
                at: Date().timeIntervalSince1970
            )
            exchanges.append(entry)
            return entry
        }
    }

    private func handleClientError(_ error: RookClientError) {
        switch error {
        case .unreachable(let message):
            activeRoute = nil
            unreachableBanner = message
        case .unauthenticated:
            isPaired = false
            seededInitialSnapshot = false
            tokenStore.clearToken()
            statusBanner = error.localizedDescription
        default:
            statusBanner = error.localizedDescription
        }
    }

    private func persistConfig() {
        let defaults = UserDefaults.standard
        defaults.set(lanURLInput.trimmingCharacters(in: .whitespacesAndNewlines), forKey: DefaultsKey.lanURL)
        defaults.set(remoteURLInput.trimmingCharacters(in: .whitespacesAndNewlines), forKey: DefaultsKey.remoteURL)
        defaults.set(deviceNameInput.trimmingCharacters(in: .whitespacesAndNewlines), forKey: DefaultsKey.deviceName)
    }
}

// MARK: - Main Content View

struct ContentView: View {
    @ObservedObject var model: RookCompanionViewModel
    @Environment(\.scenePhase) private var scenePhase
    @State private var selectedPhotoItems: [PhotosPickerItem] = []

    var body: some View {
        Group {
            if model.isPaired {
                pairedWorkspaceView
            } else {
                pairingView
            }
        }
        .preferredColorScheme(.dark)
        .sheet(isPresented: $model.showSettingsSheet) {
            SettingsSheet(model: model)
                .preferredColorScheme(.dark)
        }
        .onChange(of: scenePhase) { _, newPhase in
            model.handleScenePhaseChange(newPhase)
        }
    }

    // MARK: - Ambient Obsidian + Amber Backdrop

    private var obsidianBackdrop: some View {
        ZStack {
            RookPalette.obsidian
            RadialGradient(
                colors: [
                    RookPalette.amber.opacity(0.12),
                    RookPalette.amber.opacity(0.04),
                    Color.clear,
                ],
                center: UnitPoint(x: 0.5, y: 0.08),
                startRadius: 10,
                endRadius: 340
            )
        }
        .ignoresSafeArea()
    }

    // MARK: - Pairing View

    private var pairingView: some View {
        ZStack {
            obsidianBackdrop
            ScrollView {
                VStack(alignment: .leading, spacing: 24) {
                    VStack(spacing: 12) {
                        RookPresenceOrb(mood: .resting, onTap: {})
                            .allowsHitTesting(false)

                        Text("Connect to Rook")
                            .font(.system(size: 28, weight: .semibold, design: .serif))
                            .foregroundStyle(RookPalette.ivory)

                        Text("Pair this iPhone with your desk Rook over local HTTPS or remote VPN.")
                            .font(.system(.subheadline, design: .serif))
                            .foregroundStyle(RookPalette.dim)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 20)

                    VStack(alignment: .leading, spacing: 16) {
                        if !model.bonjourBrowser.discoveredServices.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("DISCOVERED ON WI-FI")
                                    .font(.system(size: 11, weight: .bold, design: .serif))
                                    .tracking(1.6)
                                    .foregroundStyle(RookPalette.emerald)

                                ScrollView(.horizontal, showsIndicators: false) {
                                    HStack(spacing: 8) {
                                        ForEach(model.bonjourBrowser.discoveredServices) { service in
                                            Button {
                                                model.applyDiscoveredService(service)
                                            } label: {
                                                HStack(spacing: 6) {
                                                    Image(systemName: "bonjour")
                                                        .font(.caption)
                                                    Text(service.name)
                                                        .font(.caption.weight(.semibold))
                                                }
                                                .foregroundStyle(RookPalette.paleGold)
                                                .padding(.horizontal, 12)
                                                .padding(.vertical, 7)
                                                .background(RookPalette.amber.opacity(0.14), in: Capsule())
                                                .overlay(
                                                    Capsule()
                                                        .strokeBorder(RookPalette.amber.opacity(0.5), lineWidth: 1)
                                                )
                                            }
                                            .buttonStyle(.plain)
                                        }
                                    }
                                }
                            }
                        }

                        pairingField(
                            label: "LOCAL SERVER",
                            placeholder: "https://my-mac.local:47327",
                            text: $model.lanURLInput,
                            keyboard: .URL
                        )

                        pairingField(
                            label: "REMOTE / VPN URL (OPTIONAL)",
                            placeholder: "https://my-mac.example.ts.net",
                            text: $model.remoteURLInput,
                            keyboard: .URL
                        )

                        pairingField(
                            label: "PAIRING CODE",
                            placeholder: "6-character code",
                            text: $model.pairingCodeInput,
                            capitalization: .characters,
                            monospaced: true
                        )

                        pairingField(
                            label: "DEVICE NAME",
                            placeholder: "My iPhone",
                            text: $model.deviceNameInput
                        )

                        if let message = model.unreachableBanner ?? model.statusBanner {
                            HStack(spacing: 8) {
                                Image(systemName: "exclamationmark.triangle")
                                Text(message)
                                    .font(.footnote)
                            }
                            .foregroundStyle(RookPalette.garnet)
                            .padding(.top, 2)
                        }

                        Button {
                            Task { await model.pairDevice() }
                        } label: {
                            HStack {
                                Spacer()
                                if model.isPairing {
                                    ProgressView()
                                        .tint(RookPalette.paleGold)
                                } else {
                                    Text("Pair with Rook")
                                        .font(.system(.body, design: .serif).weight(.semibold))
                                        .foregroundStyle(RookPalette.paleGold)
                                }
                                Spacer()
                            }
                            .frame(minHeight: 50)
                            .background(RookPalette.amber.opacity(0.16), in: RoundedRectangle(cornerRadius: 14))
                            .overlay(
                                RoundedRectangle(cornerRadius: 14)
                                    .strokeBorder(RookPalette.amber.opacity(0.65), lineWidth: 1)
                            )
                        }
                        .disabled(model.isPairing)
                        .padding(.top, 6)

                        Text("Port :47327 serves local HTTPS (plain HTTP uses :47326). Rook tries LAN first and fails over to your remote VPN URL automatically.")
                            .font(.caption)
                            .foregroundStyle(RookPalette.dim)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(20)
                    .background(RookPalette.surface, in: RoundedRectangle(cornerRadius: 18))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18)
                            .strokeBorder(RookPalette.hairline, lineWidth: 1)
                    )
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 32)
            }
        }
    }

    private func pairingField(
        label: String,
        placeholder: String,
        text: Binding<String>,
        keyboard: UIKeyboardType = .default,
        capitalization: TextInputAutocapitalization = .never,
        monospaced: Bool = false
    ) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label)
                .font(.system(size: 11, weight: .bold, design: .serif))
                .tracking(1.6)
                .foregroundStyle(RookPalette.amber)

            TextField(placeholder, text: text)
                .textInputAutocapitalization(capitalization)
                .autocorrectionDisabled()
                .keyboardType(keyboard)
                .font(monospaced ? .system(.title3, design: .monospaced) : .system(.body, design: .serif))
                .foregroundStyle(RookPalette.ivory)
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .background(RookPalette.obsidian.opacity(0.75), in: RoundedRectangle(cornerRadius: 12))
                .overlay(
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(RookPalette.edge, lineWidth: 1)
                )
        }
    }

    // MARK: - Paired Live Workspace (Obsidian & Gold Editorial UI)

    private var pairedWorkspaceView: some View {
        ZStack {
            obsidianBackdrop

            VStack(spacing: 0) {
                minimalHeaderBar

                if let unreachable = model.unreachableBanner {
                    vpnReconnectBanner(message: unreachable)
                } else if let notice = model.statusBanner {
                    HStack {
                        Text(notice)
                            .font(.caption)
                            .foregroundStyle(RookPalette.mutedGold)
                        Spacer()
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 6)
                }

                RookPresenceOrb(
                    mood: model.orbMood,
                    recordingElapsed: model.audioController.recordingElapsed,
                    audioLevel: { model.audioController.sampleAudioLevel() },
                    onTap: {
                        Task { await model.togglePushToTalk() }
                    }
                )
                .frame(maxWidth: .infinity)
                .padding(.top, 2)
                .padding(.bottom, 6)

                if let card = model.activeCard {
                    activeCardBanner(card: card)
                }

                transcriptList

                pillComposerBar
            }
        }
    }

    private var minimalHeaderBar: some View {
        HStack(spacing: 10) {
            HStack(spacing: 7) {
                Circle()
                    .fill(model.activeRoute == nil ? RookPalette.amber.opacity(0.65) : RookPalette.emerald)
                    .frame(width: 7, height: 7)

                Text((model.activeRoute?.rawValue ?? "Offline").uppercased())
                    .font(.system(size: 10, weight: .bold, design: .serif))
                    .tracking(1.6)
                    .foregroundStyle(RookPalette.mutedGold)

                if model.audioController.backgroundUpdatesEnabled {
                    Text("·")
                        .foregroundStyle(RookPalette.dim)
                    Image(systemName: "ear.and.waveform")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(RookPalette.amber)
                        .accessibilityLabel("Background updates active")
                }

                if model.audioController.isHoldingForBusy,
                   let reason = model.busyMonitor.status.reasonSummary {
                    Text("·")
                        .foregroundStyle(RookPalette.dim)
                    Text("HELD: \(reason.uppercased())")
                        .font(.system(size: 9, weight: .bold, design: .serif))
                        .tracking(1.2)
                        .foregroundStyle(RookPalette.amber)
                        .lineLimit(1)
                } else if model.busyMonitor.status.headphonesConnected {
                    Image(systemName: "headphones")
                        .font(.system(size: 10))
                        .foregroundStyle(RookPalette.dim)
                }
            }

            Spacer()

            Button {
                model.showSettingsSheet = true
            } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(RookPalette.mutedGold)
                    .frame(width: 34, height: 34)
                    .background(RookPalette.surface.opacity(0.75), in: Circle())
                    .overlay(
                        Circle()
                            .strokeBorder(RookPalette.hairline, lineWidth: 1)
                    )
            }
            .accessibilityLabel("Settings")
        }
        .padding(.horizontal, 20)
        .padding(.top, 8)
        .padding(.bottom, 4)
    }

    private func vpnReconnectBanner(message: String) -> some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: "wifi.exclamationmark")
                .foregroundStyle(RookPalette.amber)
            Text(message)
                .font(.caption)
                .foregroundStyle(RookPalette.ivory)
            Spacer()
            Button("Retry") {
                Task { await model.retryConnection() }
            }
            .font(.caption.weight(.semibold))
            .foregroundStyle(RookPalette.obsidian)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(RookPalette.amber, in: Capsule())
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(RookPalette.surface, in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(RookPalette.amber.opacity(0.45), lineWidth: 1)
        )
        .padding(.horizontal, 20)
        .padding(.vertical, 6)
    }

    private var transcriptList: some View {
        let visible = model.visibleExchanges
        return ScrollViewReader { proxy in
            ScrollView {
                // Use eager VStack (bounded recent journal) instead of LazyVStack so live height
                // changes while thinking/streaming never evict visible cells into a blank viewport.
                VStack(alignment: .leading, spacing: 0) {
                    if visible.isEmpty {
                        VStack(spacing: 8) {
                            Text("Tap Rook above to speak, or type below.")
                                .font(.system(.subheadline, design: .serif))
                                .foregroundStyle(RookPalette.dim)
                                .multilineTextAlignment(.center)
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.top, 36)
                        .padding(.horizontal, 32)
                    } else {
                        ForEach(Array(visible.enumerated()), id: \.element.id) { index, exchange in
                            VStack(alignment: .leading, spacing: 0) {
                                if index > 0 {
                                    Rectangle()
                                        .fill(RookPalette.hairline)
                                        .frame(height: 1)
                                        .padding(.vertical, 20)
                                }

                                EditorialExchangeRow(
                                    exchange: exchange,
                                    liveDraft: exchange.turn == model.liveDraftTurn ? model.liveDraftText : nil,
                                    isPlayingThisTurn: model.audioController.isPlaying
                                        && model.audioController.playingTurnID == exchange.turn,
                                    onToggleAudio: {
                                        Task { await model.toggleReplyAudio(for: exchange) }
                                    }
                                )
                            }
                        }
                    }

                    Color.clear
                        .frame(height: 1)
                        .id("transcript-bottom")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 22)
                .padding(.top, 10)
                .padding(.bottom, 24)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .clipped()
            .scrollIndicators(.hidden)
            .scrollDismissesKeyboard(.interactively)
            .onAppear {
                DispatchQueue.main.async {
                    proxy.scrollTo("transcript-bottom", anchor: .bottom)
                }
            }
            .onChange(of: visible.last?.id) { _, _ in
                DispatchQueue.main.async {
                    proxy.scrollTo("transcript-bottom", anchor: .bottom)
                }
            }
            .onChange(of: visible.last?.state) { _, _ in
                DispatchQueue.main.async {
                    proxy.scrollTo("transcript-bottom", anchor: .bottom)
                }
            }
        }
    }

    private func activeCardBanner(card: RookCard) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: "exclamationmark.shield.fill")
                    .foregroundStyle(RookPalette.amber)
                Text(card.desk ? "QUESTION AT DESK" : "APPROVAL NEEDED")
                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                    .tracking(1.0)
                    .foregroundStyle(RookPalette.amber)
                if let tool = card.tool, !tool.isEmpty {
                    Text("· \(tool)")
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(RookPalette.dim)
                }
                Spacer()
                if card.count > 1 {
                    Text("\(card.count) waiting")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(RookPalette.paleGold)
                }
            }

            Text(card.displayQuestion)
                .font(.system(size: 14, weight: .medium, design: .serif))
                .foregroundStyle(RookPalette.ivory)
                .lineLimit(3)

            if card.desk {
                Text("Answer this question card at your desk.")
                    .font(.caption)
                    .foregroundStyle(RookPalette.dim)
            } else {
                HStack(spacing: 10) {
                    Button {
                        Task { await model.answerActiveCard(allow: true) }
                    } label: {
                        Text("Approve")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(RookPalette.obsidian)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 7)
                            .background(RookPalette.amber, in: Capsule())
                    }
                    .buttonStyle(.plain)

                    Button {
                        Task { await model.answerActiveCard(allow: false) }
                    } label: {
                        Text("Decline")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(RookPalette.paleGold)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 7)
                            .background(RookPalette.surface, in: Capsule())
                            .overlay(
                                Capsule()
                                    .strokeBorder(RookPalette.edge, lineWidth: 1)
                            )
                    }
                    .buttonStyle(.plain)

                    Spacer()
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
        .background(RookPalette.surface, in: RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .strokeBorder(RookPalette.amber.opacity(0.5), lineWidth: 1)
        )
        .padding(.horizontal, 20)
        .padding(.vertical, 6)
    }

    private var pillComposerBar: some View {
        let canSend = (!model.textDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !model.pendingImages.isEmpty) && !model.isSending

        return VStack(spacing: 6) {
            if !model.pendingImages.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(Array(model.pendingImages.enumerated()), id: \.offset) { idx, item in
                            ZStack(alignment: .topTrailing) {
                                if let uiImage = UIImage(data: item.data) {
                                    Image(uiImage: uiImage)
                                        .resizable()
                                        .scaledToFill()
                                        .frame(width: 52, height: 52)
                                        .clipShape(RoundedRectangle(cornerRadius: 10))
                                } else {
                                    RoundedRectangle(cornerRadius: 10)
                                        .fill(RookPalette.surface)
                                        .frame(width: 52, height: 52)
                                }

                                Button {
                                    model.removePendingImage(at: idx)
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.system(size: 16))
                                        .foregroundStyle(RookPalette.ivory, RookPalette.obsidian)
                                }
                                .offset(x: 5, y: -5)
                                .accessibilityLabel("Remove attached image")
                            }
                            .padding(.top, 5)
                            .padding(.trailing, 5)
                        }
                    }
                    .padding(.horizontal, 20)
                }
            }

            HStack(alignment: .bottom, spacing: 6) {
                PhotosPicker(
                    selection: $selectedPhotoItems,
                    maxSelectionCount: 4,
                    matching: .images
                ) {
                    Image(systemName: "photo.badge.plus")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(RookPalette.mutedGold)
                        .frame(width: 34, height: 36)
                }
                .padding(.leading, 4)
                .accessibilityLabel("Attach photo or screenshot")
                .onChange(of: selectedPhotoItems) { _, newItems in
                    guard !newItems.isEmpty else { return }
                    let picked = newItems
                    selectedPhotoItems = []
                    Task { await model.addPickedPhotos(picked) }
                }

                TextField(
                    "",
                    text: $model.textDraft,
                    prompt: Text(model.pendingImages.isEmpty ? "Type to Rook" : "Add a caption (optional)")
                        .foregroundStyle(RookPalette.dim),
                    axis: .vertical
                )
                .lineLimit(1...4)
                .font(.system(.body, design: .monospaced))
                .foregroundStyle(RookPalette.paleGold)
                .tint(RookPalette.amber)
                .submitLabel(.send)
                .onSubmit {
                    Task { await model.sendTextPrompt() }
                }
                .padding(.leading, 4)
                .padding(.vertical, 10)

                Button {
                    Task { await model.togglePushToTalk() }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: model.audioController.isRecording ? "stop.fill" : "mic.fill")
                            .font(.system(size: 14, weight: .semibold))
                        if model.audioController.isRecording {
                            Text(String(format: "%.0fs", model.audioController.recordingElapsed))
                                .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        }
                    }
                    .foregroundStyle(model.audioController.isRecording ? RookPalette.obsidian : RookPalette.mutedGold)
                    .frame(minWidth: 36, minHeight: 36)
                    .padding(.horizontal, model.audioController.isRecording ? 10 : 0)
                    .background(
                        model.audioController.isRecording
                            ? RookPalette.garnet
                            : Color.clear,
                        in: Capsule()
                    )
                }
                .accessibilityLabel(model.audioController.isRecording ? "Stop recording and send" : "Push to talk")

                Button {
                    Task { await model.sendTextPrompt() }
                } label: {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 14, weight: .bold))
                        .foregroundStyle(canSend ? RookPalette.obsidian : RookPalette.amber.opacity(0.45))
                        .frame(width: 36, height: 36)
                        .background(
                            canSend ? RookPalette.amber : RookPalette.amber.opacity(0.10),
                            in: Circle()
                        )
                }
                .disabled(!canSend)
                .accessibilityLabel("Send message")
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .background(RookPalette.composerFill, in: RoundedRectangle(cornerRadius: 24))
            .overlay(
                RoundedRectangle(cornerRadius: 24)
                    .strokeBorder(RookPalette.edge, lineWidth: 1)
            )
            .padding(.horizontal, 16)
            .padding(.top, 4)
            .padding(.bottom, 12)
        }
    }
}

// MARK: - Editorial Exchange Row

private struct EditorialExchangeRow: View {
    let exchange: RookExchange
    let liveDraft: String?
    let isPlayingThisTurn: Bool
    let onToggleAudio: () -> Void

    @State private var isInternalPromptExpanded = false
    @State private var isDetailsExpanded = false

    private static let timeFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "h:mm a"
        return formatter
    }()

    private var metadataLine: String {
        let clock: String
        if exchange.at > 0 {
            clock = Self.timeFormatter.string(from: Date(timeIntervalSince1970: exchange.at))
        } else {
            clock = ""
        }
        let sourceLabel = exchange.sourceMetadataLabel
        return clock.isEmpty ? sourceLabel : "\(clock) · \(sourceLabel)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(metadataLine)
                .font(.system(size: 10, weight: .bold, design: .serif))
                .tracking(1.7)
                .foregroundStyle(RookPalette.mutedGold)

            if !exchange.text.isEmpty {
                if exchange.isHumanPrompt {
                    Text(exchange.text)
                        .font(.system(size: 15, weight: .regular, design: .monospaced))
                        .foregroundStyle(RookPalette.paleGold)
                        .lineSpacing(3)
                        .textSelection(.enabled)
                } else {
                    DisclosureGroup(isExpanded: $isInternalPromptExpanded) {
                        Text(exchange.text)
                            .font(.system(size: 13, design: .monospaced))
                            .foregroundStyle(RookPalette.dim)
                            .lineSpacing(3)
                            .padding(.top, 6)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    } label: {
                        Text(exchange.internalPromptLabel)
                            .font(.system(size: 14, weight: .regular, design: .serif).italic())
                            .foregroundStyle(RookPalette.dim)
                    }
                    .tint(RookPalette.mutedGold)
                }
            }

            if let spoken = exchange.spokenParagraph {
                Text(spoken)
                    .font(.system(size: 18, weight: .semibold, design: .serif))
                    .foregroundStyle(RookPalette.ivory)
                    .lineSpacing(4.5)
                    .textSelection(.enabled)
                    .padding(.top, 2)

                HStack(spacing: 10) {
                    Button(action: onToggleAudio) {
                        HStack(spacing: 5) {
                            Image(systemName: isPlayingThisTurn ? "stop.fill" : "play.fill")
                                .font(.system(size: 10, weight: .semibold))
                            Text(isPlayingThisTurn ? "Stop" : "Play")
                                .font(.system(size: 11, weight: .semibold, design: .serif))
                                .tracking(0.8)
                        }
                        .foregroundStyle(isPlayingThisTurn ? RookPalette.obsidian : RookPalette.mutedGold)
                        .padding(.horizontal, 11)
                        .padding(.vertical, 5)
                        .background(
                            isPlayingThisTurn
                                ? RookPalette.amber
                                : RookPalette.amber.opacity(0.08),
                            in: Capsule()
                        )
                        .overlay(
                            Capsule()
                                .strokeBorder(RookPalette.hairline, lineWidth: 1)
                        )
                    }
                    .buttonStyle(.plain)

                    if exchange.writtenDetails != nil {
                        Button {
                            withAnimation(.easeInOut(duration: 0.2)) {
                                isDetailsExpanded.toggle()
                            }
                        } label: {
                            HStack(spacing: 5) {
                                Text(isDetailsExpanded ? "Hide details" : "Details")
                                    .font(.system(size: 11, weight: .semibold, design: .serif))
                                    .tracking(0.6)
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 10, weight: .semibold))
                                    .rotationEffect(.degrees(isDetailsExpanded ? 180 : 0))
                            }
                            .foregroundStyle(RookPalette.mutedGold)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(RookPalette.surface.opacity(0.65), in: Capsule())
                            .overlay(
                                Capsule()
                                    .strokeBorder(RookPalette.hairline, lineWidth: 1)
                            )
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(isDetailsExpanded ? "Hide written details" : "Show written details")
                    }

                    Spacer()
                }
                .padding(.top, 2)

                if isDetailsExpanded, let details = exchange.writtenDetails {
                    let rendered = (try? AttributedString(
                        markdown: details,
                        options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
                    ))
                    Group {
                        if let rendered {
                            Text(rendered)
                        } else {
                            Text(details)
                        }
                    }
                    .font(.system(size: 15, weight: .regular, design: .serif))
                    .foregroundStyle(RookPalette.ivory.opacity(0.8))
                    .lineSpacing(4)
                    .textSelection(.enabled)
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(RookPalette.surface.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12)
                            .strokeBorder(RookPalette.hairline, lineWidth: 1)
                    )
                    .padding(.top, 4)
                }
            } else if let draft = liveDraft, !draft.isEmpty {
                Text(draft)
                    .font(.system(size: 17, weight: .regular, design: .serif))
                    .foregroundStyle(RookPalette.ivory.opacity(0.82))
                    .lineSpacing(4.5)
                    .padding(.top, 2)
            } else {
                HStack(spacing: 8) {
                    ProgressView()
                        .controlSize(.mini)
                        .tint(RookPalette.amber)
                    Text(exchange.state.uppercased())
                        .font(.system(size: 10, weight: .bold, design: .serif))
                        .tracking(1.6)
                        .foregroundStyle(RookPalette.paleGold)
                }
                .padding(.top, 2)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - Settings Sheet

private struct SettingsSheet: View {
    @ObservedObject var model: RookCompanionViewModel
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section("Voice & Background") {
                    Toggle(isOn: Binding(
                        get: { model.audioController.backgroundUpdatesEnabled },
                        set: { model.setBackgroundUpdatesEnabled($0) }
                    )) {
                        VStack(alignment: .leading, spacing: 3) {
                            Label("Background updates", systemImage: "ear.and.waveform")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(RookPalette.ivory)
                            Text("Keeps Rook ready to speak while locked; pauses automatically during calls or other audio.")
                                .font(.caption)
                                .foregroundStyle(RookPalette.dim)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .tint(RookPalette.amber)

                    Toggle(isOn: $model.voiceRepliesEnabled) {
                        Label("Speak replies while open", systemImage: "speaker.wave.2")
                            .font(.subheadline)
                            .foregroundStyle(RookPalette.ivory)
                    }
                    .tint(RookPalette.amber)

                    HStack {
                        Label("Lock Screen notifications", systemImage: "bell.badge")
                            .font(.subheadline)
                            .foregroundStyle(RookPalette.ivory)
                        Spacer()
                        if model.notificationHelper.authorizationStatus == .notDetermined {
                            Button("Enable") {
                                Task { await model.notificationHelper.requestPermission() }
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(RookPalette.amber)
                        } else {
                            Text(model.notificationHelper.statusDescription)
                                .font(.caption)
                                .foregroundStyle(RookPalette.dim)
                        }
                    }
                    LabeledContent("Live Activities", value: model.liveActivityManager.isSupported ? "Enabled" : "Off / Unsupported")
                }

                Section("Desk Proximity") {
                    Toggle(isOn: Binding(
                        get: { model.proximityBeacon.isEnabled },
                        set: { model.proximityBeacon.isEnabled = $0 }
                    )) {
                        VStack(alignment: .leading, spacing: 3) {
                            Label("Proximity Beacon", systemImage: "dot.radiowaves.left.and.right")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(RookPalette.ivory)
                            Text("Advertises a low-energy Bluetooth beacon so your Mac notices when you walk away.")
                                .font(.caption)
                                .foregroundStyle(RookPalette.dim)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .tint(RookPalette.amber)

                    LabeledContent("Beacon Status", value: model.proximityBeacon.stateDescription)
                }

                Section {
                    TextField("https://my-mac.local:47327", text: $model.lanURLInput)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    TextField("Remote / VPN URL", text: $model.remoteURLInput)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    if !model.bonjourBrowser.discoveredServices.isEmpty {
                        ForEach(model.bonjourBrowser.discoveredServices) { service in
                            Button {
                                model.applyDiscoveredService(service)
                                dismiss()
                            } label: {
                                HStack {
                                    Label(service.name, systemImage: "bonjour")
                                        .foregroundStyle(RookPalette.paleGold)
                                    Spacer()
                                    Text(service.baseURLString)
                                        .font(.caption.monospaced())
                                        .foregroundStyle(RookPalette.dim)
                                }
                            }
                        }
                    }
                } header: {
                    Text("Server Endpoints")
                } footer: {
                    Text("Port :47327 is Rook's local HTTPS port (plain HTTP uses :47326). Bonjour (_rook._tcp) auto-discovers home LAN changes.")
                }

                Section("Apple Watch") {
                    LabeledContent("Watch Session", value: model.watchBridge.isWatchReachable ? "Reachable" : "Background")
                    if let activity = model.watchBridge.lastWatchActivity {
                        LabeledContent("Last Watch Action", value: activity)
                    }
                }

                Section {
                    Button("Save & Reconnect") {
                        Task {
                            await model.saveEndpointsAndReconnect()
                            dismiss()
                        }
                    }
                    .foregroundStyle(RookPalette.amber)

                    Button("Unpair Device", role: .destructive) {
                        Task {
                            await model.unpairDevice()
                            dismiss()
                        }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(RookPalette.obsidian)
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                        .foregroundStyle(RookPalette.amber)
                }
            }
        }
    }
}
