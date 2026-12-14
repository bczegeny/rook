import SwiftUI

/// Visual presence states for Rook's signature gold-dust particle orb.
enum RookOrbMood: Equatable {
    case resting
    case listening
    case thinking
    case speaking
    case disconnected

    var labelText: String {
        switch self {
        case .resting:
            return "Tap to talk"
        case .listening:
            return "Listening"
        case .thinking:
            return "Thinking"
        case .speaking:
            return "Speaking"
        case .disconnected:
            return "Offline"
        }
    }

    var accessibilityActionLabel: String {
        switch self {
        case .listening:
            return "Stop and send to Rook"
        case .speaking:
            return "Stop Rook speaking and talk"
        case .resting, .thinking, .disconnected:
            return "Talk to Rook"
        }
    }
}

/// Smooth 60 fps SwiftUI particle orb rendering Rook's signature warm gold dust.
struct RookPresenceOrb: View {
    let mood: RookOrbMood
    var recordingElapsed: TimeInterval = 0
    let onTap: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    private struct DustGrain {
        let angle: Double
        let radialOffset: Double
        let phase: Double
        let speed: Double
        let size: Double
        let toneIndex: Int
        let echo: Bool
    }

    // Deterministic ~96-particle table allocated once so 60 fps frames do zero heap allocations.
    private static let grains: [DustGrain] = {
        var result: [DustGrain] = []
        let count = 96
        result.reserveCapacity(count)
        for i in 0..<count {
            let fi = Double(i)
            let frac = fi / Double(count)
            // Golden-ratio quasi-random hashes for organic distribution without jitter.
            let h1 = (fi * 0.61803398875).truncatingRemainder(dividingBy: 1.0)
            let h2 = (fi * 0.38196601125 + 0.17).truncatingRemainder(dividingBy: 1.0)
            let h3 = (fi * 0.75487766625 + 0.31).truncatingRemainder(dividingBy: 1.0)
            result.append(
                DustGrain(
                    angle: frac * 2.0 * .pi,
                    radialOffset: (h1 - 0.5) * 2.0,
                    phase: h2 * 2.0 * .pi,
                    speed: 0.78 + 0.44 * h3,
                    size: 1.35 + 1.55 * h1,
                    toneIndex: i % 5,
                    echo: i % 4 == 0
                )
            )
        }
        return result
    }()

    var body: some View {
        Button(action: onTap) {
            VStack(spacing: 6) {
                TimelineView(.animation) { timeline in
                    let t = timeline.date.timeIntervalSinceReferenceDate
                    Canvas(opaque: false, rendersAsynchronously: true) { context, size in
                        drawOrb(in: &context, size: size, time: t)
                    }
                    .frame(width: 136, height: 136)
                }

                HStack(spacing: 6) {
                    Text(mood.labelText.uppercased())
                        .font(.system(size: 11, weight: .bold, design: .serif))
                        .tracking(2.0)
                        .foregroundStyle(labelColor)

                    if mood == .listening && recordingElapsed > 0 {
                        Text(String(format: "%.1fs", recordingElapsed))
                            .font(.system(size: 11, weight: .semibold, design: .monospaced))
                            .foregroundStyle(Color(red: 0.96, green: 0.74, blue: 0.28))
                    }
                }
            }
            .padding(.vertical, 4)
            .padding(.horizontal, 16)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(mood.accessibilityActionLabel)
        .accessibilityHint("Toggles voice input with Rook")
    }

    private var labelColor: Color {
        switch mood {
        case .listening:
            return Color(red: 0.96, green: 0.74, blue: 0.28)
        case .speaking:
            return Color(red: 0.94, green: 0.78, blue: 0.42)
        case .thinking:
            return Color(red: 0.89, green: 0.67, blue: 0.26)
        case .resting:
            return Color(red: 0.72, green: 0.61, blue: 0.37)
        case .disconnected:
            return Color(red: 0.56, green: 0.53, blue: 0.48).opacity(0.75)
        }
    }

    private func paletteColor(index: Int, dimmed: Bool) -> Color {
        if dimmed {
            return colorScheme == .dark
                ? Color(red: 0.56, green: 0.50, blue: 0.40)
                : Color(red: 0.52, green: 0.46, blue: 0.36)
        }

        if colorScheme == .dark {
            switch index {
            case 0: return Color(red: 0.88, green: 0.57, blue: 0.14) // deep amber
            case 1: return Color(red: 0.96, green: 0.74, blue: 0.28) // rich gold
            case 2: return Color(red: 1.00, green: 0.85, blue: 0.48) // honey gold
            case 3: return Color(red: 1.00, green: 0.93, blue: 0.72) // bright spark
            default: return Color(red: 0.80, green: 0.50, blue: 0.16) // warm bronze
            }
        } else {
            // Deepened warm golds for crisp readability on light surfaces (matching desktop light dust).
            switch index {
            case 0: return Color(red: 0.68, green: 0.41, blue: 0.06)
            case 1: return Color(red: 0.78, green: 0.53, blue: 0.10)
            case 2: return Color(red: 0.86, green: 0.63, blue: 0.16)
            case 3: return Color(red: 0.92, green: 0.73, blue: 0.26)
            default: return Color(red: 0.60, green: 0.35, blue: 0.06)
            }
        }
    }

    private func drawOrb(in context: inout GraphicsContext, size: CGSize, time t: TimeInterval) {
        let center = CGPoint(x: size.width * 0.5, y: size.height * 0.5)
        let baseRadius = min(size.width, size.height) * 0.34

        // 1. Subtle radial ambient glow behind the dust.
        drawAmbientGlow(in: &context, center: center, baseRadius: baseRadius, time: t)

        // 2. Soft pulsing outer ring while actively listening.
        if mood == .listening {
            let pulse = 0.5 + 0.5 * sin(t * 4.4)
            let ringRadius = baseRadius * (1.20 + 0.14 * pulse)
            let ringRect = CGRect(
                x: center.x - ringRadius,
                y: center.y - ringRadius,
                width: ringRadius * 2,
                height: ringRadius * 2
            )
            context.stroke(
                Path(ellipseIn: ringRect),
                with: .color(Color(red: 0.98, green: 0.74, blue: 0.24).opacity(0.28 - 0.14 * pulse)),
                lineWidth: 1.5
            )
        }

        // 3. Draw each gold-dust particle according to the active mood.
        let isDimmed = (mood == .disconnected)
        for grain in Self.grains {
            let sample = particlePosition(grain: grain, center: center, baseRadius: baseRadius, time: t)
            let shimmer = 0.76 + 0.24 * sin(t * (1.8 + grain.speed) + grain.phase)
            let alpha = max(0.08, min(1.0, sample.brightness * shimmer))
            let radius = grain.size * sample.scale

            let color = paletteColor(index: grain.toneIndex, dimmed: isDimmed).opacity(alpha)
            let dotRect = CGRect(
                x: sample.point.x - radius,
                y: sample.point.y - radius,
                width: radius * 2,
                height: radius * 2
            )
            context.fill(Path(ellipseIn: dotRect), with: .color(color))
        }
    }

    private func drawAmbientGlow(
        in context: inout GraphicsContext,
        center: CGPoint,
        baseRadius: Double,
        time t: TimeInterval
    ) {
        let glowRadius: Double
        let coreOpacity: Double
        let glowCenter: CGPoint

        switch mood {
        case .resting:
            let breath = 0.5 + 0.5 * sin(t * 1.1)
            glowRadius = baseRadius * (1.42 + 0.06 * breath)
            coreOpacity = colorScheme == .dark ? 0.20 : 0.14
            glowCenter = center
        case .listening:
            let pulse = 0.5 + 0.5 * sin(t * 4.4)
            glowRadius = baseRadius * (1.58 + 0.14 * pulse)
            coreOpacity = colorScheme == .dark ? (0.34 + 0.08 * pulse) : (0.24 + 0.06 * pulse)
            glowCenter = center
        case .thinking:
            glowRadius = baseRadius * 1.50
            coreOpacity = colorScheme == .dark ? 0.28 : 0.18
            glowCenter = CGPoint(x: center.x + cos(t * 1.8) * 6.0, y: center.y)
        case .speaking:
            let cadence = 0.5 + 0.5 * sin(t * 3.8)
            glowRadius = baseRadius * (1.48 + 0.16 * cadence)
            coreOpacity = colorScheme == .dark ? (0.30 + 0.08 * cadence) : (0.20 + 0.06 * cadence)
            glowCenter = center
        case .disconnected:
            glowRadius = baseRadius * 1.25
            coreOpacity = 0.06
            glowCenter = center
        }

        let gradient = Gradient(colors: [
            Color(red: 0.98, green: 0.76, blue: 0.26).opacity(coreOpacity),
            Color(red: 0.92, green: 0.62, blue: 0.16).opacity(coreOpacity * 0.35),
            Color.clear,
        ])
        let rect = CGRect(
            x: glowCenter.x - glowRadius,
            y: glowCenter.y - glowRadius,
            width: glowRadius * 2,
            height: glowRadius * 2
        )
        context.fill(
            Path(ellipseIn: rect),
            with: .radialGradient(
                gradient,
                center: glowCenter,
                startRadius: 2,
                endRadius: glowRadius
            )
        )
    }

    private struct ParticleSample {
        let point: CGPoint
        let brightness: Double
        let scale: Double
    }

    private func particlePosition(
        grain: DustGrain,
        center: CGPoint,
        baseRadius: Double,
        time t: TimeInterval
    ) -> ParticleSample {
        switch mood {
        case .resting:
            // Calm, gently drifting circular gold ring.
            let theta = grain.angle + t * 0.26 * grain.speed
            let breath = sin(t * 1.15) * 1.8
            let drift = sin(t * 1.3 + grain.phase) * 2.4
            let ringR = baseRadius * (grain.echo ? 0.84 : 0.98) + grain.radialOffset * 5.2 + breath + drift
            let x = center.x + cos(theta) * ringR
            let y = center.y + sin(theta) * ringR
            return ParticleSample(
                point: CGPoint(x: x, y: y),
                brightness: grain.echo ? 0.56 : 0.84,
                scale: 0.92
            )

        case .listening:
            // Brighter, slightly expanded pulsing amber/gold ring with live ripple waves.
            let pulse = sin(t * 4.4)
            let theta = grain.angle + t * 0.65 * grain.speed
            let wave = sin(theta * 5.0 - t * 5.2) * 3.8 + cos(theta * 9.0 + t * 3.6) * 1.6
            let ringR = baseRadius * (grain.echo ? 0.92 : 1.12)
                + pulse * 4.5
                + grain.radialOffset * 5.8
                + wave
            let x = center.x + cos(theta) * ringR
            let y = center.y + sin(theta) * ringR
            return ParticleSample(
                point: CGPoint(x: x, y: y),
                brightness: grain.echo ? 0.78 : 1.0,
                scale: 1.08 + 0.08 * pulse
            )

        case .thinking:
            // Smooth figure-8 / lemniscate orbit matching Rook's desktop/phone thinking flow.
            let u = grain.angle + t * 1.45 * grain.speed
            let su = sin(u)
            let cu = cos(u)
            let a = baseRadius * 1.30
            let b = baseRadius * 1.08
            let spread = grain.radialOffset * 5.6
            let wobble = sin(t * 2.6 + grain.phase) * 2.2
            let x = center.x + a * su + spread * 0.45 * cu
            let y = center.y + b * su * cu + spread + wobble
            let depthLight = 0.58 + 0.42 * (0.5 * (cu + 1.0))
            return ParticleSample(
                point: CGPoint(x: x, y: y),
                brightness: depthLight,
                scale: 0.88 + 0.24 * (0.5 * (cu + 1.0))
            )

        case .speaking:
            // Rhythmic breathing gold ring with harmonic vocal cadence.
            let primaryBreath = sin(t * 3.8)
            let harmonic = sin(t * 8.6 + grain.phase * 0.5) * 0.35
            let theta = grain.angle + t * 0.48 * grain.speed
            let ripple = sin(theta * 4.0 + t * 4.2) * 2.6
            let ringR = baseRadius * (grain.echo ? 0.82 : 1.04)
                + (primaryBreath + harmonic) * 5.8
                + grain.radialOffset * 5.4
                + ripple
            let x = center.x + cos(theta) * ringR
            let y = center.y + sin(theta) * ringR
            return ParticleSample(
                point: CGPoint(x: x, y: y),
                brightness: grain.echo ? 0.72 : 0.96,
                scale: 0.96 + 0.14 * (0.5 + 0.5 * primaryBreath)
            )

        case .disconnected:
            // Dimmed quiet dust.
            let theta = grain.angle + t * 0.06 * grain.speed
            let ringR = baseRadius * 0.86 + grain.radialOffset * 7.0
            let x = center.x + cos(theta) * ringR
            let y = center.y + sin(theta) * ringR
            return ParticleSample(
                point: CGPoint(x: x, y: y),
                brightness: 0.30,
                scale: 0.82
            )
        }
    }
}
