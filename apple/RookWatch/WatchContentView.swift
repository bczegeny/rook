import SwiftUI

struct WatchContentView: View {
    @ObservedObject var proxy: PhoneProxy
    @ObservedObject var audio: WatchAudio
    @ObservedObject var actionTrigger: WatchActionTrigger

    @State private var quickAskDraft = ""
    @State private var playbackError: String?

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 10) {
                    headerStrip

                    talkButton

                    TextField("Dictate…", text: $quickAskDraft)
                        .onSubmit {
                            let text = quickAskDraft
                            quickAskDraft = ""
                            Task { await proxy.sendAsk(text: text) }
                        }

                    replyCard

                    if let playbackError {
                        Text(playbackError)
                            .font(.caption2)
                            .foregroundStyle(.orange)
                            .multilineTextAlignment(.center)
                    }
                }
                .padding(.horizontal, 6)
            }
            .navigationTitle("Rook")
            .task {
                await proxy.refreshLatest()
            }
            .onChange(of: actionTrigger.pendingAutoListenID) { _, newValue in
                guard newValue != nil else { return }
                actionTrigger.pendingAutoListenID = nil
                Task {
                    if !audio.isRecording {
                        await toggleTalk()
                    }
                }
            }
        }
    }

    private var headerStrip: some View {
        HStack {
            Text(proxy.transportLabel)
                .font(.caption2.weight(.semibold))
                .foregroundStyle(.secondary)
            Spacer()
            Text(proxy.statusText)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
    }

    private var talkButton: some View {
        Button {
            Task { await toggleTalk() }
        } label: {
            VStack(spacing: 4) {
                Image(systemName: audio.isRecording ? "stop.fill" : "mic.fill")
                    .font(.title2)
                Text(audio.isRecording ? String(format: "Send %.1fs", audio.recordingElapsed) : "Talk")
                    .font(.headline)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 12)
        }
        .buttonStyle(.borderedProminent)
        .tint(audio.isRecording ? .red : .blue)
    }

    private var replyCard: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(proxy.latestReply)
                .font(.footnote)
                .foregroundStyle(.primary)
                .frame(maxWidth: .infinity, alignment: .leading)

            HStack(spacing: 8) {
                Button {
                    Task { await playLatestReply() }
                } label: {
                    Label(audio.isPlaying ? "Stop" : "Play Reply", systemImage: audio.isPlaying ? "stop.circle.fill" : "play.circle.fill")
                        .font(.caption2.weight(.semibold))
                }
                .buttonStyle(.bordered)
                .disabled(proxy.latestTurnID == nil)

                Button {
                    Task { await proxy.refreshLatest() }
                } label: {
                    Image(systemName: "arrow.clockwise")
                        .font(.caption2)
                }
                .buttonStyle(.bordered)
            }
        }
        .padding(8)
        .background(Color.secondary.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
    }

    private func toggleTalk() async {
        playbackError = nil
        if audio.isRecording {
            guard let fileURL = audio.stopRecording() else { return }
            await proxy.sendRecordedAudio(fileURL: fileURL)
        } else {
            let granted = await audio.requestMicrophonePermission()
            guard granted else {
                playbackError = "Allow microphone access in Watch Settings."
                return
            }
            do {
                try audio.startRecording()
            } catch {
                playbackError = error.localizedDescription
            }
        }
    }

    private func playLatestReply() async {
        playbackError = nil
        if audio.isPlaying {
            audio.stopPlayback()
            return
        }
        do {
            let data = try await proxy.fetchLatestReplyAudio()
            try audio.playM4A(data: data)
        } catch {
            playbackError = error.localizedDescription
        }
    }
}
