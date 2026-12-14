import AVFoundation
import Foundation

/// Handles 16 kHz mono AAC (`.m4a`) voice recording and reply audio playback on Apple Watch.
/// Routes playback cleanly to Watch-paired AirPods or the built-in Watch speaker (Series 10 / Ultra 2+).
@MainActor
final class WatchAudio: NSObject, ObservableObject {
    @Published private(set) var isRecording = false
    @Published private(set) var isPlaying = false
    @Published private(set) var recordingElapsed: TimeInterval = 0

    private var recorder: AVAudioRecorder?
    private var recordingURL: URL?
    private var recordingTimer: Timer?
    private var recordingStartDate: Date?
    private var player: AVAudioPlayer?

    func requestMicrophonePermission() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }

    func startRecording() throws {
        stopPlayback()

        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [])
        try session.setActive(true, options: [])

        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("rook-watch-\(UUID().uuidString).m4a")

        let settings: [String: Any] = [
            AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
            AVSampleRateKey: 16_000.0,
            AVNumberOfChannelsKey: 1,
            AVEncoderAudioQualityKey: AVAudioQuality.medium.rawValue,
            AVEncoderBitRateKey: 32_000,
        ]

        let newRecorder = try AVAudioRecorder(url: url, settings: settings)
        guard newRecorder.record() else {
            throw NSError(
                domain: "RookWatchAudio",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "Could not start Watch recording."]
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

    /// Stops recording and returns the temporary `.m4a` file URL. Caller owns cleanup after upload/transfer.
    func stopRecording() -> URL? {
        recordingTimer?.invalidate()
        recordingTimer = nil
        recordingStartDate = nil

        recorder?.stop()
        recorder = nil
        isRecording = false

        let finishedURL = recordingURL
        recordingURL = nil
        return finishedURL
    }

    func cancelRecording() {
        if let url = stopRecording() {
            try? FileManager.default.removeItem(at: url)
        }
    }

    func playM4A(data: Data) throws {
        stopPlayback()

        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playback, mode: .spokenAudio, options: [])
        try session.setActive(true, options: [])

        let audioPlayer = try AVAudioPlayer(data: data)
        audioPlayer.delegate = self
        audioPlayer.prepareToPlay()
        player = audioPlayer
        isPlaying = audioPlayer.play()
    }

    func stopPlayback() {
        player?.stop()
        player = nil
        isPlaying = false
    }
}

extension WatchAudio: AVAudioPlayerDelegate {
    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor [weak self] in
            self?.player = nil
            self?.isPlaying = false
        }
    }
}
