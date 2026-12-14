import Foundation
#if canImport(ActivityKit) && os(iOS)
import ActivityKit
#endif

/// Shared Live Activity / Dynamic Island content state (cross-platform so RookCoreTests can verify it on macOS).
public struct RookLiveActivityState: Codable, Hashable, Sendable {
    public enum Phase: String, Codable, Hashable, Sendable {
        case thinking
        case speaking
        case waitingCard
        case ready
    }

    public let phase: Phase
    public let statusTitle: String
    public let detailText: String
    public let toolName: String?
    public let cardCount: Int
    public let updatedAt: Date

    public init(
        phase: Phase,
        statusTitle: String,
        detailText: String,
        toolName: String? = nil,
        cardCount: Int = 0,
        updatedAt: Date = Date()
    ) {
        self.phase = phase
        self.statusTitle = statusTitle
        self.detailText = detailText
        self.toolName = toolName
        self.cardCount = cardCount
        self.updatedAt = updatedAt
    }

    public var isActive: Bool {
        phase != .ready
    }

    /// Maps current Rook SSE/snapshot state into a concise Live Activity / Dynamic Island state.
    public static func from(
        rookState: String,
        activityLabel: String? = nil,
        card: RookCard? = nil,
        draftText: String? = nil,
        now: Date = Date()
    ) -> RookLiveActivityState {
        if let card {
            let title = card.desk ? "Question at Desk" : "Approval Needed"
            return RookLiveActivityState(
                phase: .waitingCard,
                statusTitle: title,
                detailText: Self.clamp(card.displayQuestion, maxLength: 140),
                toolName: card.tool,
                cardCount: max(1, card.count),
                updatedAt: now
            )
        }

        let normalized = rookState.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let cleanActivity = (activityLabel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanDraft = (draftText ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        switch normalized {
        case "speaking":
            let detail = !cleanDraft.isEmpty ? cleanDraft : (!cleanActivity.isEmpty ? cleanActivity : "Rook is speaking.")
            return RookLiveActivityState(
                phase: .speaking,
                statusTitle: "Speaking",
                detailText: Self.clamp(detail, maxLength: 140),
                updatedAt: now
            )
        case "thinking", "transcribing", "listening", "permission", "working":
            let detail = !cleanActivity.isEmpty ? cleanActivity : (!cleanDraft.isEmpty ? cleanDraft : "Working on your request…")
            let title = normalized == "transcribing" ? "Transcribing" : "Thinking"
            return RookLiveActivityState(
                phase: .thinking,
                statusTitle: title,
                detailText: Self.clamp(detail, maxLength: 140),
                updatedAt: now
            )
        default:
            return RookLiveActivityState(
                phase: .ready,
                statusTitle: "Ready",
                detailText: "Rook is standing by.",
                updatedAt: now
            )
        }
    }

    private static func clamp(_ text: String, maxLength: Int) -> String {
        let collapsed = text.split(whereSeparator: { $0.isNewline || $0.isWhitespace }).joined(separator: " ")
        guard collapsed.count > maxLength else { return collapsed }
        return String(collapsed.prefix(max(1, maxLength - 1))) + "…"
    }
}

#if canImport(ActivityKit) && os(iOS)
public struct RookTurnAttributes: ActivityAttributes {
    public typealias ContentState = RookLiveActivityState

    public let sessionLabel: String

    public init(sessionLabel: String = "Rook") {
        self.sessionLabel = sessionLabel
    }
}
#endif
