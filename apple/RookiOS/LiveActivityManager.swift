import ActivityKit
import Foundation
import RookCore

/// Manages Rook's Lock Screen Live Activity & Dynamic Island presence on supported iPhones.
/// Gracefully no-ops on devices where Live Activities are unsupported or disabled by the user.
@MainActor
final class LiveActivityManager: ObservableObject {
    @Published private(set) var isActivityActive = false

    private var currentActivity: Activity<RookTurnAttributes>?
    private var lastState: RookLiveActivityState?
    private var endTask: Task<Void, Never>?

    var isSupported: Bool {
        ActivityAuthorizationInfo().areActivitiesEnabled
    }

    init() {
        // Reattach to any existing Live Activity from a previous launch.
        if let existing = Activity<RookTurnAttributes>.activities.first {
            currentActivity = existing
            isActivityActive = true
        }
    }

    func sync(
        rookState: String,
        activityLabel: String?,
        card: RookCard?,
        draftText: String?
    ) {
        let next = RookLiveActivityState.from(
            rookState: rookState,
            activityLabel: activityLabel,
            card: card,
            draftText: draftText
        )

        guard next.isActive else {
            scheduleEndIfNeeded(finalState: next)
            return
        }

        endTask?.cancel()
        endTask = nil

        guard isSupported else {
            return
        }

        if let activity = currentActivity {
            guard lastState?.phase != next.phase
                || lastState?.statusTitle != next.statusTitle
                || lastState?.detailText != next.detailText
                || lastState?.cardCount != next.cardCount else {
                return
            }
            lastState = next
            let content = ActivityContent(state: next, staleDate: Date().addingTimeInterval(300))
            Task {
                await activity.update(content)
            }
            return
        }

        let attributes = RookTurnAttributes(sessionLabel: "Rook")
        let content = ActivityContent(state: next, staleDate: Date().addingTimeInterval(300))
        do {
            let activity = try Activity.request(
                attributes: attributes,
                content: content,
                pushType: nil
            )
            currentActivity = activity
            lastState = next
            isActivityActive = true
        } catch {
            // Gracefully ignore when Live Activities are unavailable or restricted.
            isActivityActive = false
        }
    }

    func endImmediately() {
        endTask?.cancel()
        endTask = nil
        guard let activity = currentActivity else {
            isActivityActive = false
            return
        }
        currentActivity = nil
        lastState = nil
        isActivityActive = false
        let finalContent = ActivityContent(
            state: RookLiveActivityState.from(rookState: "ready"),
            staleDate: nil
        )
        Task {
            await activity.end(finalContent, dismissalPolicy: .immediate)
        }
    }

    private func scheduleEndIfNeeded(finalState: RookLiveActivityState) {
        guard let activity = currentActivity else {
            isActivityActive = false
            return
        }
        endTask?.cancel()
        lastState = finalState
        let finalContent = ActivityContent(state: finalState, staleDate: nil)
        endTask = Task { [weak self] in
            await activity.update(finalContent)
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            guard !Task.isCancelled else { return }
            await activity.end(finalContent, dismissalPolicy: .after(Date().addingTimeInterval(2)))
            await MainActor.run {
                if self?.currentActivity?.id == activity.id {
                    self?.currentActivity = nil
                    self?.lastState = nil
                    self?.isActivityActive = false
                }
            }
        }
    }
}
