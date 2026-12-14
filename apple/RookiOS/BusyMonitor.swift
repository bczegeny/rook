import AVFoundation
import CallKit
import Foundation
import RookCore

@MainActor
final class BusyMonitor: NSObject, ObservableObject {
    @Published private(set) var status = BusyStatus()

    var isBusy: Bool {
        status.isBusy
    }

    private let callObserver = CXCallObserver()
    private var notificationTokens: [NSObjectProtocol] = []
    private var isSelfPlaying = false

    override init() {
        super.init()
        callObserver.setDelegate(self, queue: .main)
        subscribeAudioNotifications()
        refresh()
    }

    deinit {
        for token in notificationTokens {
            NotificationCenter.default.removeObserver(token)
        }
    }

    func setSelfPlaying(_ playing: Bool) {
        isSelfPlaying = playing
        refresh()
    }

    func refresh() {
        let session = AVAudioSession.sharedInstance()
        let route = session.currentRoute

        let inCall = callObserver.calls.contains { !$0.hasEnded }

        let hfpInputActive = route.inputs.contains { $0.portType == .bluetoothHFP }
        let hfpOutputActive = route.outputs.contains { $0.portType == .bluetoothHFP }
        let bluetoothHFPActive = hfpInputActive || hfpOutputActive

        let headphonePortTypes: Set<AVAudioSession.Port> = [
            .headphones,
            .bluetoothA2DP,
            .bluetoothLE,
            .bluetoothHFP,
            .usbAudio,
        ]
        let headphonesConnected = route.outputs.contains { headphonePortTypes.contains($0.portType) }

        let otherAudioActive = session.secondaryAudioShouldBeSilencedHint
            || (!isSelfPlaying && session.isOtherAudioPlaying)

        let next = BusyStatus(
            inCall: inCall,
            bluetoothHFPActive: bluetoothHFPActive,
            otherAudioActive: otherAudioActive,
            headphonesConnected: headphonesConnected
        )
        if next != status {
            status = next
        }
    }

    private func subscribeAudioNotifications() {
        let center = NotificationCenter.default
        let names: [Notification.Name] = [
            AVAudioSession.routeChangeNotification,
            AVAudioSession.interruptionNotification,
            AVAudioSession.silenceSecondaryAudioHintNotification,
        ]
        for name in names {
            let token = center.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in
                    self?.refresh()
                }
            }
            notificationTokens.append(token)
        }
    }
}

extension BusyMonitor: CXCallObserverDelegate {
    nonisolated func callObserver(_ callObserver: CXCallObserver, callChanged call: CXCall) {
        Task { @MainActor [weak self] in
            self?.refresh()
        }
    }
}
