import Foundation
import UIKit
import UserNotifications

/// Manages native local Lock Screen & Apple Watch notifications for Rook replies and proactive notices.
@MainActor
final class NotificationHelper: NSObject, ObservableObject {
    @Published private(set) var authorizationStatus: UNAuthorizationStatus = .notDetermined

    /// Called on the main actor when the user taps a Rook notification carrying a turn identifier.
    var onOpenTurn: ((String) -> Void)?

    private let center: UNUserNotificationCenter

    init(center: UNUserNotificationCenter = .current()) {
        self.center = center
        super.init()
        center.delegate = self
        Task { await refreshAuthorizationStatus() }
    }

    func refreshAuthorizationStatus() async {
        let settings = await center.notificationSettings()
        authorizationStatus = settings.authorizationStatus
    }

    @discardableResult
    func requestPermission() async -> Bool {
        do {
            let granted = try await center.requestAuthorization(options: [.alert, .sound, .badge])
            await refreshAuthorizationStatus()
            return granted
        } catch {
            await refreshAuthorizationStatus()
            return false
        }
    }

    /// Posts an immediate local notification when the app is backgrounded or the screen is locked.
    /// Pass `silent: true` when spoken audio is already playing so the notification chime does not interrupt playback.
    /// Returns `true` when a notification request was scheduled.
    @discardableResult
    func postUpdate(turnId: String?, title: String = "Rook", body: String, silent: Bool = false) -> Bool {
        guard UIApplication.shared.applicationState != .active else {
            return false
        }

        let trimmed = body.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }

        let content = UNMutableNotificationContent()
        content.title = title
        content.body = trimmed.count > 240 ? String(trimmed.prefix(237)) + "…" : trimmed
        content.sound = silent ? nil : .default
        if let turnId, !turnId.isEmpty {
            content.userInfo["turn"] = turnId
        }

        let identifier: String
        if let turnId, !turnId.isEmpty {
            identifier = "rook-turn-\(turnId)"
        } else {
            identifier = "rook-update-\(UUID().uuidString)"
        }

        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: nil)
        center.add(request)
        return true
    }

    var statusDescription: String {
        switch authorizationStatus {
        case .authorized, .provisional, .ephemeral:
            return "Enabled"
        case .denied:
            return "Denied in Settings"
        case .notDetermined:
            return "Not requested"
        @unknown default:
            return "Unknown"
        }
    }
}

extension NotificationHelper: UNUserNotificationCenterDelegate {
    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        // Only act on an explicit tap to open the app — ignore Watch glances / dismissals
        // (UNNotificationDismissActionIdentifier) so glancing at or clearing a notification never replays audio.
        guard response.actionIdentifier == UNNotificationDefaultActionIdentifier else {
            completionHandler()
            return
        }
        let turnId = response.notification.request.content.userInfo["turn"] as? String
        if let turnId, !turnId.isEmpty {
            Task { @MainActor [weak self] in
                self?.onOpenTurn?(turnId)
            }
        }
        completionHandler()
    }

    nonisolated func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        // Avoid duplicating banners while Rook is already in the foreground.
        completionHandler([])
    }
}
