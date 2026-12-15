import AVFoundation
import Combine
import Foundation
import MediaPlayer
import RookCore

@MainActor
final class AudioController: NSObject, ObservableObject {
    struct QueuedClip: Equatable {
        let id: String
        let turnID: String?
        let title: String
        let subtitle: String?
        let data: Data
    }

    @Published private(set) var isRecording = false
    @Published private(set) var isPlaying = false
    @Published private(set) var playingTurnID: String?
    @Published private(set) var isHoldingForBusy = false
    @Published private(set) var heldClipCount = 0
    @Published private(set) var recordingElapsed: TimeInterval = 0
    @Published var backgroundUpdatesEnabled: Bool {
        didSet {
            if backgroundUpdatesEnabled != oldValue {
                UserDefaults.standard.set(backgroundUpdatesEnabled, forKey: Self.backgroundUpdatesKey)
                handleBackgroundUpdatesToggleChanged()
            }
        }
    }

    private static let backgroundUpdatesKey = "rook.config.backgroundUpdatesEnabled"
    private static let silentWAVData: Data = SilentWAVGenerator.makeData(sampleRate: 8_000, durationSeconds: 1)

    private let busyMonitor: BusyMonitor
    private var cancellables: Set<AnyCancellable> = []
    private var interruptionToken: NSObjectProtocol?

    private var recorder: AVAudioRecorder?
    private var recordingURL: URL?
    private var recordingTimer: Timer?
    private var recordingStartDate: Date?

    private var keepalivePlayer: AVAudioPlayer?
    private var player: AVAudioPlayer?
    private var smoothedAudioLevel: Float = 0
    private var pendingQueue: [QueuedClip] = []
    private var currentClip: QueuedClip?
    private var remoteCommandsRegistered = false

    init(busyMonitor: BusyMonitor) {
        self.busyMonitor = busyMonitor
        self.backgroundUpdatesEnabled = UserDefaults.standard.bool(forKey: Self.backgroundUpdatesKey)
        super.init()
        observeBusyMonitor()
        observeAudioInterruptions()
        if backgroundUpdatesEnabled {
            handleBackgroundUpdatesToggleChanged()
        }
    }

    deinit {
        if let interruptionToken {
            NotificationCenter.default.removeObserver(interruptionToken)
        }
    }

    // MARK: - 16 kHz Mono AAC (.m4a) Push-to-Talk Recording

    func requestMicrophonePermission() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }

    func startRecording() throws {
        stopKeepalive()
        stopPlayback(clearQueue: false, restoreKeepalive: false)

        let session = AVAudioSession.sharedInstance()
        try session.setCategory(
            .playAndRecord,
            mode: .voiceChat,
            options: [.defaultToSpeaker, .allowBluetoothHFP]
        )
        try session.setActive(true, options: [])

        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("rook-ptt-\(UUID().uuidString).m4a")

        let settings: [String: Any] = [
            AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
            AVSampleRateKey: 16_000.0,
            AVNumberOfChannelsKey: 1,
            AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue,
            AVEncoderBitRateKey: 32_000,
        ]

        let newRecorder = try AVAudioRecorder(url: url, settings: settings)
        newRecorder.isMeteringEnabled = true
        guard newRecorder.record() else {
            throw NSError(
                domain: "RookAudio",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "Could not start microphone recording."]
            )
        }

        recorder = newRecorder
        recordingURL = url
        isRecording = true
        recordingStartDate = Date()
        recordingElapsed = 0

        recordingTimer?.invalidate()
        recordingTimer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard let self, let start = self.recordingStartDate else { return }
                self.recordingElapsed = Date().timeIntervalSince(start)
            }
        }
    }

    func stopRecording() -> Data? {
        recordingTimer?.invalidate()
        recordingTimer = nil
        recordingStartDate = nil

        recorder?.stop()
        recorder = nil
        isRecording = false
        smoothedAudioLevel = 0

        defer {
            if let url = recordingURL {
                try? FileManager.default.removeItem(at: url)
            }
            recordingURL = nil
            if backgroundUpdatesEnabled {
                startKeepaliveIfNeeded()
            } else {
                deactivateSessionPolitely()
            }
        }

        guard let url = recordingURL else { return nil }
        return try? Data(contentsOf: url)
    }

    func cancelRecording() {
        _ = stopRecording()
    }

    /// Samples current microphone (while recording) or playback (while speaking) energy in `0...1`
    /// without publishing SwiftUI state changes, so the 60 fps Metal orb stays smooth and battery-light.
    func sampleAudioLevel() -> Float {
        let rawDB: Float?
        if isRecording, let recorder, recorder.isRecording {
            recorder.updateMeters()
            rawDB = recorder.averagePower(forChannel: 0)
        } else if isPlaying, let player, player.isPlaying {
            player.updateMeters()
            rawDB = player.averagePower(forChannel: 0)
        } else {
            rawDB = nil
        }

        let target: Float
        if let db = rawDB {
            // Map -50 dB..0 dB onto 0..1 with a gentle perceptual curve.
            let clamped = max(-50.0, min(0.0, db))
            let linear = (clamped + 50.0) / 50.0
            target = powf(linear, 1.35)
        } else {
            target = 0
        }

        // Fast attack, smooth natural release.
        let coeff: Float = target > smoothedAudioLevel ? 0.36 : 0.14
        smoothedAudioLevel += (target - smoothedAudioLevel) * coeff
        if smoothedAudioLevel < 0.002 {
            smoothedAudioLevel = 0
        }
        return smoothedAudioLevel
    }

    // MARK: - Playback & Locked-Screen Background Updates

    func playNow(data: Data, turnID: String? = nil, title: String = "Rook · Speaking", subtitle: String? = nil) {
        let clip = QueuedClip(
            id: UUID().uuidString,
            turnID: turnID,
            title: title,
            subtitle: subtitle,
            data: data
        )
        pendingQueue.removeAll()
        heldClipCount = 0
        isHoldingForBusy = false
        startPlayback(clip: clip)
    }

    /// Enqueues a clip for Background updates playback, automatically holding when `busyMonitor.isBusy` is true.
    func enqueueBackgroundClip(
        id: String,
        turnID: String? = nil,
        data: Data,
        title: String = "Rook · Speaking",
        subtitle: String? = nil
    ) {
        let clip = QueuedClip(id: id, turnID: turnID, title: title, subtitle: subtitle, data: data)
        pendingQueue.append(clip)
        heldClipCount = pendingQueue.count

        busyMonitor.refresh()
        if busyMonitor.isBusy {
            isHoldingForBusy = true
            updateNowPlaying(
                title: "Rook · Held",
                subtitle: busyMonitor.status.reasonSummary ?? "Paused for active audio",
                isPlaying: false
            )
            return
        }

        isHoldingForBusy = false
        if !isPlaying && !isRecording {
            drainNextClip()
        }
    }

    func resumeHeldPlaybackIfPossible() {
        busyMonitor.refresh()
        guard !busyMonitor.isBusy else {
            isHoldingForBusy = !pendingQueue.isEmpty || player != nil
            return
        }
        isHoldingForBusy = false
        if let player, !player.isPlaying, let clip = currentClip {
            stopKeepalive()
            configureDuckingPlaybackSession()
            busyMonitor.setSelfPlaying(true)
            let started = player.play()
            isPlaying = started
            playingTurnID = started ? clip.turnID : nil
            updateNowPlaying(
                title: "Rook · Speaking",
                subtitle: clip.subtitle,
                duration: player.duration,
                elapsed: player.currentTime,
                isPlaying: started
            )
            return
        }
        if !isPlaying && !isRecording {
            drainNextClip()
        }
    }

    func stopPlayback(clearQueue: Bool = true, restoreKeepalive: Bool = true) {
        player?.stop()
        player = nil
        currentClip = nil
        isPlaying = false
        playingTurnID = nil
        busyMonitor.setSelfPlaying(false)
        if clearQueue {
            pendingQueue.removeAll()
            heldClipCount = 0
            isHoldingForBusy = false
        }
        if backgroundUpdatesEnabled {
            if restoreKeepalive && !isRecording {
                startKeepaliveIfNeeded()
            } else {
                updateNowPlaying(
                    title: "Rook · Listening for updates",
                    subtitle: "Background updates",
                    isPlaying: false
                )
            }
        } else {
            clearNowPlaying()
            if restoreKeepalive && !isRecording {
                deactivateSessionPolitely()
            }
        }
    }

    /// Re-asserts the polite silent keepalive if Background updates are enabled and Rook is idle.
    func ensureBackgroundKeepaliveIfEnabled() {
        if backgroundUpdatesEnabled && !isRecording && !isPlaying {
            startKeepaliveIfNeeded()
        }
    }

    // MARK: - Private Keepalive & Audio Session Management

    private func handleBackgroundUpdatesToggleChanged() {
        if backgroundUpdatesEnabled {
            registerRemoteCommandsIfNeeded()
            if !isRecording && !isPlaying {
                startKeepaliveIfNeeded()
            }
        } else {
            stopKeepalive()
            stopPlayback(clearQueue: true, restoreKeepalive: false)
            clearNowPlaying()
            if !isRecording {
                deactivateSessionPolitely()
            }
        }
    }

    /// Loops an in-memory 1-second zero-amplitude silent WAV at volume 0.0 ONLY while
    /// `backgroundUpdatesEnabled` is true, keeping iOS from suspending the SSE socket after lock.
    private func startKeepaliveIfNeeded() {
        guard backgroundUpdatesEnabled, !isRecording, !isPlaying else { return }

        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .spokenAudio, options: [.mixWithOthers])
        try? session.setActive(true, options: [])

        if let existing = keepalivePlayer, existing.isPlaying {
            updateIdleNowPlaying()
            return
        }

        do {
            let silentPlayer = try AVAudioPlayer(data: Self.silentWAVData)
            silentPlayer.volume = 0.0
            silentPlayer.numberOfLoops = -1
            silentPlayer.prepareToPlay()
            silentPlayer.play()
            keepalivePlayer = silentPlayer
            registerRemoteCommandsIfNeeded()
            updateIdleNowPlaying()
        } catch {
            keepalivePlayer = nil
        }
    }

    private func stopKeepalive() {
        keepalivePlayer?.stop()
        keepalivePlayer = nil
    }

    private func configureDuckingPlaybackSession() {
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
        try? session.setActive(true, options: [])
    }

    private func deactivateSessionPolitely() {
        let session = AVAudioSession.sharedInstance()
        try? session.setActive(false, options: [.notifyOthersOnDeactivation])
    }

    private func updateIdleNowPlaying() {
        if isHoldingForBusy, let reason = busyMonitor.status.reasonSummary {
            updateNowPlaying(title: "Rook · Held", subtitle: reason, isPlaying: false)
        } else {
            updateNowPlaying(
                title: "Rook · Listening for updates",
                subtitle: "Background updates",
                isPlaying: false
            )
        }
    }

    private func observeBusyMonitor() {
        busyMonitor.$status
            .receive(on: DispatchQueue.main)
            .sink { [weak self] status in
                self?.handleBusyStatusChange(status)
            }
            .store(in: &cancellables)
    }

    private func observeAudioInterruptions() {
        interruptionToken = NotificationCenter.default.addObserver(
            forName: AVAudioSession.interruptionNotification,
            object: nil,
            queue: .main
        ) { [weak self] notification in
            let typeRaw = notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt
            Task { @MainActor [weak self] in
                guard let self, let typeRaw,
                      let type = AVAudioSession.InterruptionType(rawValue: typeRaw) else {
                    return
                }
                switch type {
                case .began:
                    self.stopKeepalive()
                    if let player = self.player, player.isPlaying {
                        player.pause()
                        self.isPlaying = false
                        self.busyMonitor.setSelfPlaying(false)
                        if self.backgroundUpdatesEnabled {
                            self.isHoldingForBusy = true
                        }
                    }
                case .ended:
                    self.busyMonitor.refresh()
                    if self.backgroundUpdatesEnabled && !self.isRecording {
                        if self.isHoldingForBusy && !self.busyMonitor.isBusy {
                            self.resumeHeldPlaybackIfPossible()
                        } else if !self.isPlaying {
                            self.startKeepaliveIfNeeded()
                        }
                    }
                @unknown default:
                    break
                }
            }
        }
    }

    private func handleBusyStatusChange(_ status: BusyStatus) {
        guard backgroundUpdatesEnabled || isHoldingForBusy else { return }

        if status.isBusy {
            if let player, player.isPlaying {
                player.pause()
                isPlaying = false
                busyMonitor.setSelfPlaying(false)
                isHoldingForBusy = true
                updateNowPlaying(
                    title: "Rook · Held",
                    subtitle: status.reasonSummary ?? "Paused for active audio",
                    isPlaying: false
                )
            } else if !pendingQueue.isEmpty {
                isHoldingForBusy = true
                updateNowPlaying(
                    title: "Rook · Held",
                    subtitle: status.reasonSummary ?? "Paused for active audio",
                    isPlaying: false
                )
            }
        } else if isHoldingForBusy {
            resumeHeldPlaybackIfPossible()
        }
    }

    private func drainNextClip() {
        busyMonitor.refresh()
        if backgroundUpdatesEnabled && busyMonitor.isBusy {
            isHoldingForBusy = !pendingQueue.isEmpty
            return
        }
        guard !pendingQueue.isEmpty else {
            heldClipCount = 0
            isHoldingForBusy = false
            if backgroundUpdatesEnabled && !isRecording {
                startKeepaliveIfNeeded()
            } else if !isRecording {
                clearNowPlaying()
                deactivateSessionPolitely()
            }
            return
        }
        let next = pendingQueue.removeFirst()
        heldClipCount = pendingQueue.count
        startPlayback(clip: next)
    }

    private func startPlayback(clip: QueuedClip) {
        stopKeepalive()

        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.playback, mode: .spokenAudio, options: [.duckOthers])
            try session.setActive(true, options: [])

            let audioPlayer = try AVAudioPlayer(data: clip.data)
            audioPlayer.delegate = self
            audioPlayer.isMeteringEnabled = true
            audioPlayer.prepareToPlay()

            player = audioPlayer
            currentClip = clip
            busyMonitor.setSelfPlaying(true)
            let started = audioPlayer.play()
            isPlaying = started
            playingTurnID = started ? clip.turnID : nil
            registerRemoteCommandsIfNeeded()
            updateNowPlaying(
                title: "Rook · Speaking",
                subtitle: clip.subtitle ?? "Rook",
                duration: audioPlayer.duration,
                elapsed: 0,
                isPlaying: started
            )
            if !started {
                player = nil
                currentClip = nil
                playingTurnID = nil
                busyMonitor.setSelfPlaying(false)
                if backgroundUpdatesEnabled {
                    startKeepaliveIfNeeded()
                }
            }
        } catch {
            busyMonitor.setSelfPlaying(false)
            isPlaying = false
            playingTurnID = nil
            currentClip = nil
            if backgroundUpdatesEnabled {
                startKeepaliveIfNeeded()
            }
        }
    }

    private func registerRemoteCommandsIfNeeded() {
        guard !remoteCommandsRegistered else { return }
        remoteCommandsRegistered = true

        let commands = MPRemoteCommandCenter.shared()
        commands.playCommand.isEnabled = true
        commands.playCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                self?.resumeHeldPlaybackIfPossible()
            }
            return .success
        }

        commands.pauseCommand.isEnabled = true
        commands.pauseCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                self.player?.pause()
                self.isPlaying = false
                self.busyMonitor.setSelfPlaying(false)
                self.updateNowPlaying(
                    title: "Rook · Paused",
                    subtitle: self.currentClip?.subtitle ?? "Background updates",
                    isPlaying: false
                )
            }
            return .success
        }

        commands.stopCommand.isEnabled = true
        commands.stopCommand.addTarget { [weak self] _ in
            Task { @MainActor in
                self?.stopPlayback(clearQueue: true)
            }
            return .success
        }
    }

    private func updateNowPlaying(
        title: String,
        subtitle: String?,
        duration: TimeInterval? = nil,
        elapsed: TimeInterval? = nil,
        isPlaying: Bool
    ) {
        var info: [String: Any] = [
            MPMediaItemPropertyTitle: title,
            MPMediaItemPropertyArtist: subtitle ?? "Rook",
            MPNowPlayingInfoPropertyPlaybackRate: isPlaying ? 1.0 : 0.0,
        ]
        if let duration {
            info[MPMediaItemPropertyPlaybackDuration] = duration
        }
        if let elapsed {
            info[MPNowPlayingInfoPropertyElapsedPlaybackTime] = elapsed
        }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
    }

    private func clearNowPlaying() {
        MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
    }
}

extension AudioController: AVAudioPlayerDelegate {
    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            guard let self else { return }
            guard self.player === player else { return }
            self.player = nil
            self.currentClip = nil
            self.isPlaying = false
            self.playingTurnID = nil
            self.busyMonitor.setSelfPlaying(false)
            self.drainNextClip()
        }
    }
}
