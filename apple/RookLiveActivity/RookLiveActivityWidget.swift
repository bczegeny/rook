import ActivityKit
import RookCore
import SwiftUI
import WidgetKit

private enum LivePalette {
    static let obsidian = Color(red: 11.0 / 255.0, green: 12.0 / 255.0, blue: 15.0 / 255.0)
    static let ivory = Color(red: 243.0 / 255.0, green: 237.0 / 255.0, blue: 224.0 / 255.0)
    static let amber = Color(red: 228.0 / 255.0, green: 168.0 / 255.0, blue: 59.0 / 255.0)
    static let dim = Color(red: 146.0 / 255.0, green: 141.0 / 255.0, blue: 135.0 / 255.0)
    static let emerald = Color(red: 92.0 / 255.0, green: 204.0 / 255.0, blue: 132.0 / 255.0)
}

struct RookLiveActivityWidget: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: RookTurnAttributes.self) { context in
            // Lock Screen / Notification Center banner
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 8) {
                    Image(systemName: iconName(for: context.state.phase))
                        .foregroundStyle(accentColor(for: context.state.phase))
                        .font(.system(size: 14, weight: .semibold))

                    Text("ROOK · \(context.state.statusTitle.uppercased())")
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .tracking(0.8)
                        .foregroundStyle(accentColor(for: context.state.phase))

                    Spacer()

                    if context.state.phase == .waitingCard, context.state.cardCount > 1 {
                        Text("\(context.state.cardCount) waiting")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(LivePalette.ivory)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 2)
                            .background(LivePalette.amber.opacity(0.22), in: Capsule())
                    } else if let tool = context.state.toolName, !tool.isEmpty {
                        Text(tool)
                            .font(.system(size: 11, design: .monospaced))
                            .foregroundStyle(LivePalette.dim)
                    }
                }

                Text(context.state.detailText)
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(LivePalette.ivory)
                    .lineLimit(2)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 13)
            .activityBackgroundTint(LivePalette.obsidian)
            .activitySystemActionForegroundColor(LivePalette.amber)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    HStack(spacing: 6) {
                        Image(systemName: iconName(for: context.state.phase))
                            .foregroundStyle(accentColor(for: context.state.phase))
                            .font(.system(size: 15, weight: .semibold))
                        Text("Rook")
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(LivePalette.ivory)
                    }
                }

                DynamicIslandExpandedRegion(.trailing) {
                    Text(context.state.statusTitle)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(accentColor(for: context.state.phase))
                }

                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 4) {
                        if let tool = context.state.toolName, !tool.isEmpty {
                            Text(tool)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(LivePalette.dim)
                        }
                        Text(context.state.detailText)
                            .font(.system(size: 13))
                            .foregroundStyle(LivePalette.ivory)
                            .lineLimit(2)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 2)
                }
            } compactLeading: {
                Image(systemName: iconName(for: context.state.phase))
                    .foregroundStyle(accentColor(for: context.state.phase))
                    .font(.system(size: 13, weight: .semibold))
            } compactTrailing: {
                Text(compactLabel(for: context.state))
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(accentColor(for: context.state.phase))
            } minimal: {
                Image(systemName: iconName(for: context.state.phase))
                    .foregroundStyle(accentColor(for: context.state.phase))
                    .font(.system(size: 13, weight: .semibold))
            }
            .keylineTint(accentColor(for: context.state.phase))
        }
    }

    private func iconName(for phase: RookLiveActivityState.Phase) -> String {
        switch phase {
        case .thinking:
            return "sparkles"
        case .speaking:
            return "waveform"
        case .waitingCard:
            return "exclamationmark.shield.fill"
        case .ready:
            return "checkmark.circle.fill"
        }
    }

    private func accentColor(for phase: RookLiveActivityState.Phase) -> Color {
        switch phase {
        case .thinking:
            return LivePalette.amber
        case .speaking:
            return LivePalette.emerald
        case .waitingCard:
            return LivePalette.amber
        case .ready:
            return LivePalette.dim
        }
    }

    private func compactLabel(for state: RookLiveActivityState) -> String {
        switch state.phase {
        case .thinking:
            return "Think"
        case .speaking:
            return "Speak"
        case .waitingCard:
            return state.cardCount > 1 ? "\(state.cardCount)!" : "Approve"
        case .ready:
            return "Ready"
        }
    }
}
