import AppIntents
import Foundation

/// Coordinates instant push-to-talk launches from the Apple Watch Ultra Action Button,
/// Smart Stack widget, or Shortcuts.
@MainActor
final class WatchActionTrigger: ObservableObject {
    static let shared = WatchActionTrigger()

    @Published var pendingAutoListenID: UUID?

    private init() {}

    func requestImmediateListen() {
        pendingAutoListenID = UUID()
    }
}

struct TalkToRookIntent: AppIntent {
    static var title: LocalizedStringResource = "Talk to Rook"
    static var description = IntentDescription("Open Rook on Apple Watch and start push-to-talk immediately.")
    static var openAppWhenRun: Bool = true

    @MainActor
    func perform() async throws -> some IntentResult {
        WatchActionTrigger.shared.requestImmediateListen()
        return .result()
    }
}

struct RookWatchShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: TalkToRookIntent(),
            phrases: [
                "Talk to \(.applicationName)",
                "Ask \(.applicationName)",
            ],
            shortTitle: "Talk to Rook",
            systemImageName: "mic.fill"
        )
    }
}
