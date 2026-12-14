import SwiftUI

@main
struct RookWatchApp: App {
    @StateObject private var proxy = PhoneProxy()
    @StateObject private var audio = WatchAudio()
    @ObservedObject private var actionTrigger = WatchActionTrigger.shared

    var body: some Scene {
        WindowGroup {
            WatchContentView(
                proxy: proxy,
                audio: audio,
                actionTrigger: actionTrigger
            )
        }
    }
}
