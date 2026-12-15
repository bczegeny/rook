import Metal
import MetalKit
import SwiftUI
import simd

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

/// GPU-accelerated Metal gold-dust presence orb mirroring desktop Rook's particle swarm:
/// 480 spring-damped grains, 2D curl-noise drift, 3D mood formations (resting loop,
/// audio-reactive listening orb, rotating thinking lattice, pulsing speaking sphere),
/// warm additive gold bloom in dark mode, deepened gold dust in light mode, and
/// Big Bang state-transition bursts.
struct RookPresenceOrb: View {
    let mood: RookOrbMood
    var recordingElapsed: TimeInterval = 0
    var audioLevel: (() -> Float)? = nil
    let onTap: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        Button(action: onTap) {
            VStack(spacing: 4) {
                ZStack {
                    if MTLCreateSystemDefaultDevice() != nil {
                        RookDustMetalView(
                            mood: mood,
                            isDark: colorScheme == .dark,
                            audioLevel: audioLevel
                        )
                    } else {
                        Circle()
                            .stroke(Color(red: 0.95, green: 0.70, blue: 0.28).opacity(0.6), lineWidth: 2)
                            .padding(24)
                    }
                }
                .frame(width: 124, height: 124)

                HStack(spacing: 6) {
                    Text(mood.labelText.uppercased())
                        .font(.system(size: 10, weight: .bold, design: .serif))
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
}

// MARK: - Metal View & Gold-Dust Particle Engine

private struct RookDustPointGPU {
    var positionNDC: SIMD2<Float>
    var pointSize: Float
    var bloomSize: Float
    var color: SIMD4<Float>
    var bloomAlpha: Float
}

private struct RookDustMetalView: UIViewRepresentable {
    let mood: RookOrbMood
    let isDark: Bool
    let audioLevel: (() -> Float)?

    func makeCoordinator() -> RookDustMetalRenderer {
        RookDustMetalRenderer(mood: mood, isDark: isDark, audioLevel: audioLevel)
    }

    func makeUIView(context: Context) -> MTKView {
        let view = MTKView()
        view.device = MTLCreateSystemDefaultDevice()
        view.isOpaque = false
        view.backgroundColor = .clear
        view.layer.isOpaque = false
        view.clearColor = MTLClearColor(red: 0, green: 0, blue: 0, alpha: 0)
        view.framebufferOnly = true
        view.colorPixelFormat = .bgra8Unorm
        view.enableSetNeedsDisplay = false
        view.isPaused = false
        view.preferredFramesPerSecond = (mood == .resting || mood == .disconnected) ? 30 : 60
        view.isUserInteractionEnabled = false

        context.coordinator.configure(view: view)
        view.delegate = context.coordinator
        return view
    }

    func updateUIView(_ uiView: MTKView, context: Context) {
        let targetFPS = (mood == .resting || mood == .disconnected) ? 30 : 60
        if uiView.preferredFramesPerSecond != targetFPS {
            uiView.preferredFramesPerSecond = targetFPS
        }
        context.coordinator.update(mood: mood, isDark: isDark, audioLevel: audioLevel)
    }
}

private final class RookDustMetalRenderer: NSObject, MTKViewDelegate {
    private static let particleCount = 480

    private struct Grain {
        var pos: SIMD3<Float>
        var vel: SIMD3<Float>
        let seedAngle: Float
        let radialJitter: Float
        let phase: Float
        let speed: Float
        let baseSize: Float
        let springK: Float
        let damping: Float
        let curlWeight: Float
        let toneIndex: Int      // 0..2 gold tones, 3 = rare blue fleck, 4 = warm ember
        let sphereDir: SIMD3<Float>
        let latticePos: SIMD3<Float>
    }

    private var device: MTLDevice?
    private var commandQueue: MTLCommandQueue?
    private var darkBloomPipeline: MTLRenderPipelineState?
    private var darkCorePipeline: MTLRenderPipelineState?
    private var lightBloomPipeline: MTLRenderPipelineState?
    private var lightCorePipeline: MTLRenderPipelineState?
    private var vertexBuffer: MTLBuffer?

    private var grains: [Grain] = []
    private var mood: RookOrbMood
    private var isDark: Bool
    private var audioLevelProvider: (() -> Float)?

    private var elapsed: Float = 0
    private var lastFrameTime: CFTimeInterval = CACurrentMediaTime()
    private var burstEnergy: Float = 1.0  // Initial wake Big Bang
    private var moodAge: Float = 0

    // Desktop Rook palette (overlay.py: AMBER, HONEY, PALE_GOLD, DUST_BLUE, EMBER)
    private static let darkPalette: [SIMD3<Float>] = [
        SIMD3(0.950, 0.700, 0.280), // AMBER
        SIMD3(0.975, 0.810, 0.490), // HONEY
        SIMD3(1.000, 0.920, 0.700), // PALE_GOLD
        SIMD3(0.400, 0.760, 1.000), // DUST_BLUE (rare cool fleck)
        SIMD3(0.840, 0.480, 0.180), // warm bronze / ember accent
    ]

    // Light-mode deepened gold dust (matching overlay.py LIGHT_DEPTH = 0.52 in HLS)
    private static let lightPalette: [SIMD3<Float>] = darkPalette.map { deepenHLS($0, factor: 0.52) }

    init(mood: RookOrbMood, isDark: Bool, audioLevel: (() -> Float)?) {
        self.mood = mood
        self.isDark = isDark
        self.audioLevelProvider = audioLevel
        super.init()
        buildParticles()
    }

    func configure(view: MTKView) {
        guard let dev = view.device else { return }
        device = dev
        commandQueue = dev.makeCommandQueue()
        vertexBuffer = dev.makeBuffer(
            length: MemoryLayout<RookDustPointGPU>.stride * Self.particleCount,
            options: .storageModeShared
        )

        guard let library = dev.makeDefaultLibrary() else { return }
        darkBloomPipeline = makePipeline(
            device: dev,
            library: library,
            vertex: "rookDustBloomVertex",
            fragment: "rookDustBloomFragment",
            pixelFormat: view.colorPixelFormat,
            additive: true
        )
        darkCorePipeline = makePipeline(
            device: dev,
            library: library,
            vertex: "rookDustCoreVertex",
            fragment: "rookDustCoreFragment",
            pixelFormat: view.colorPixelFormat,
            additive: true
        )
        lightBloomPipeline = makePipeline(
            device: dev,
            library: library,
            vertex: "rookDustBloomVertex",
            fragment: "rookDustBloomFragment",
            pixelFormat: view.colorPixelFormat,
            additive: false
        )
        lightCorePipeline = makePipeline(
            device: dev,
            library: library,
            vertex: "rookDustCoreVertex",
            fragment: "rookDustCoreFragment",
            pixelFormat: view.colorPixelFormat,
            additive: false
        )
    }

    func update(mood newMood: RookOrbMood, isDark newIsDark: Bool, audioLevel: (() -> Float)?) {
        self.isDark = newIsDark
        self.audioLevelProvider = audioLevel
        if newMood != self.mood {
            let previous = self.mood
            self.mood = newMood
            self.moodAge = 0
            triggerTransitionBurst(from: previous, to: newMood)
        }
    }

    func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) {}

    func draw(in view: MTKView) {
        guard let commandQueue,
              let drawable = view.currentDrawable,
              let passDesc = view.currentRenderPassDescriptor,
              let vertexBuffer else {
            return
        }

        let bloomPipe = isDark ? darkBloomPipeline : lightBloomPipeline
        let corePipe = isDark ? darkCorePipeline : lightCorePipeline
        guard let bloomPipe, let corePipe else { return }

        let now = CACurrentMediaTime()
        let dt = Float(min(0.05, max(1.0 / 120.0, now - lastFrameTime)))
        lastFrameTime = now
        elapsed += dt
        moodAge += dt
        burstEnergy = max(0, burstEnergy - dt * 1.65)

        let rawAudio = audioLevelProvider?() ?? 0
        let audio = min(1.0, max(0.0, rawAudio))
        let scale = Float(max(1.0, view.contentScaleFactor))

        stepPhysics(dt: dt, audio: audio, scale: scale, into: vertexBuffer)

        guard let cmdBuffer = commandQueue.makeCommandBuffer(),
              let encoder = cmdBuffer.makeRenderCommandEncoder(descriptor: passDesc) else {
            return
        }

        // Pass 1: Soft warm gold bloom halos
        encoder.setRenderPipelineState(bloomPipe)
        encoder.setVertexBuffer(vertexBuffer, offset: 0, index: 0)
        encoder.drawPrimitives(type: .point, vertexStart: 0, vertexCount: Self.particleCount)

        // Pass 2: Crisp luminous dust grains
        encoder.setRenderPipelineState(corePipe)
        encoder.setVertexBuffer(vertexBuffer, offset: 0, index: 0)
        encoder.drawPrimitives(type: .point, vertexStart: 0, vertexCount: Self.particleCount)

        encoder.endEncoding()
        cmdBuffer.present(drawable)
        cmdBuffer.commit()
    }

    // MARK: - Particle Initialization & Big Bang Transitions

    private func buildParticles() {
        let count = Self.particleCount
        grains.reserveCapacity(count)
        let goldenAngle: Float = .pi * (3.0 - sqrt(5.0))

        // Build a 3D crystalline lattice shell for `thinking` (8x8x8 grid filtered to inner-to-outer shell)
        var latticePoints: [SIMD3<Float>] = []
        latticePoints.reserveCapacity(count)
        let gridN = 8
        for ix in 0..<gridN {
            for iy in 0..<gridN {
                for iz in 0..<gridN {
                    let nx = (Float(ix) / Float(gridN - 1)) * 2 - 1
                    let ny = (Float(iy) / Float(gridN - 1)) * 2 - 1
                    let nz = (Float(iz) / Float(gridN - 1)) * 2 - 1
                    let r = sqrt(nx * nx + ny * ny + nz * nz)
                    if r <= 1.12 {
                        latticePoints.append(SIMD3(nx * 0.56, ny * 0.56, nz * 0.56))
                    }
                }
            }
        }

        for i in 0..<count {
            let fi = Float(i)
            let frac = fi / Float(count)
            let h1 = (fi * 0.61803398875).truncatingRemainder(dividingBy: 1.0)
            let h2 = (fi * 0.38196601125 + 0.17).truncatingRemainder(dividingBy: 1.0)
            let h3 = (fi * 0.75487766625 + 0.31).truncatingRemainder(dividingBy: 1.0)

            // Fibonacci sphere direction for listening/speaking orbs
            let y = 1.0 - (frac * 2.0)
            let ringR = sqrt(max(0, 1.0 - y * y))
            let theta = goldenAngle * fi
            let sphereDir = SIMD3<Float>(cos(theta) * ringR, y, sin(theta) * ringR)

            let lattice = latticePoints[i % latticePoints.count]

            // Tone distribution: ~88% warm gold, ~6% rare cool blue flecks, ~6% bronze/ember
            let toneIndex: Int
            if i % 17 == 0 {
                toneIndex = 3 // DUST_BLUE fleck
            } else if i % 16 == 5 {
                toneIndex = 4 // warm bronze
            } else {
                toneIndex = i % 3 // AMBER / HONEY / PALE_GOLD
            }

            // Start clustered near origin with slight outward velocity for initial wake Big Bang
            let startPos = sphereDir * (0.06 + 0.12 * h1)
            let startVel = sphereDir * (0.9 + 1.4 * h3)

            // Desktop curl squared weighting: most stay close to form, a few wander out
            let curlWeight = (0.25 + 0.75 * h2) * (0.25 + 0.75 * h2)

            grains.append(
                Grain(
                    pos: startPos,
                    vel: startVel,
                    seedAngle: frac * 2.0 * .pi,
                    radialJitter: (h1 - 0.5) * 2.0,
                    phase: h2 * 2.0 * .pi,
                    speed: 0.75 + 0.50 * h3,
                    baseSize: 1.6 + 2.3 * h1,
                    springK: 14.0 + 10.0 * h3,
                    damping: 5.2 + 2.4 * h2,
                    curlWeight: curlWeight,
                    toneIndex: toneIndex,
                    sphereDir: sphereDir,
                    latticePos: lattice
                )
            )
        }
    }

    private func triggerTransitionBurst(from: RookOrbMood, to: RookOrbMood) {
        // Stronger Big Bang when waking into an active state; gentler swell when settling to rest.
        let strength: Float
        switch to {
        case .listening, .speaking:
            strength = 1.35
        case .thinking:
            strength = 1.15
        case .resting:
            strength = 0.65
        case .disconnected:
            strength = 0.35
        }
        burstEnergy = min(1.4, max(burstEnergy, strength))

        for i in grains.indices {
            let dir = simd_length(grains[i].pos) > 0.02
                ? simd_normalize(grains[i].pos)
                : grains[i].sphereDir
            let kick = strength * (0.55 + 0.85 * grains[i].curlWeight)
            grains[i].vel += dir * kick
        }
    }

    // MARK: - Per-Frame Spring + Curl-Noise + 3D Projection

    private func stepPhysics(dt: Float, audio: Float, scale: Float, into buffer: MTLBuffer) {
        let outPtr = buffer.contents().bindMemory(to: RookDustPointGPU.self, capacity: Self.particleCount)
        let palette = isDark ? Self.darkPalette : Self.lightPalette
        let t = elapsed

        // Ripple origin on listening orb: facing viewer, slightly up and right (overlay.py:554)
        let rippleOrigin = simd_normalize(SIMD3<Float>(0.38, 0.42, 0.82))

        // 3D rotation angles for lattice / sphere
        let rotY = t * (mood == .thinking ? 0.55 : 0.28)
        let rotX = sin(t * 0.35) * 0.32 + (mood == .thinking ? t * 0.24 : 0.18)
        let cosY = cos(rotY), sinY = sin(rotY)
        let cosX = cos(rotX), sinX = sin(rotX)

        // Quiet comet angle on resting loop
        let cometAngle = (t * 0.75).truncatingRemainder(dividingBy: 2.0 * .pi)

        for i in 0..<Self.particleCount {
            let g = grains[i]
            let target = targetPosition(
                for: g,
                time: t,
                audio: audio,
                rippleOrigin: rippleOrigin,
                cosY: cosY,
                sinY: sinY,
                cosX: cosX,
                sinX: sinX
            )

            // 2D divergence-free curl-noise drift
            let curl = curlField(x: g.pos.x * 2.4, y: g.pos.y * 2.4, t: t * 0.55)
            let curlAmp: Float = (mood == .disconnected ? 0.20 : 0.14) * g.curlWeight

            // Soft springs while speaking (overlay.py:559), snappier while listening/thinking
            let kScale: Float = (mood == .speaking) ? 0.72 : (mood == .listening ? 1.15 : 1.0)
            let springForce = (target - g.pos) * (g.springK * kScale)
            let dragForce = -g.vel * g.damping
            let accel = springForce + dragForce + SIMD3<Float>(curl.x * curlAmp, curl.y * curlAmp, 0)

            var vel = g.vel + accel * dt
            var pos = g.pos + vel * dt
            // Keep numerical stability even across frame hiccups
            if simd_length(vel) > 5.0 {
                vel = simd_normalize(vel) * 5.0
            }
            if simd_length(pos) > 1.35 {
                pos = simd_normalize(pos) * 1.35
            }
            grains[i].vel = vel
            grains[i].pos = pos

            // Perspective 3D projection into NDC (-1...1)
            let camZ: Float = 2.65
            let persp = camZ / max(0.8, camZ - pos.z)
            let ndc = SIMD2<Float>(pos.x * persp, pos.y * persp)

            // Depth brightness (overlay.py depth_floor = 0.9 on far side, brighter on near side)
            let depthNorm = max(0.0, min(1.0, (pos.z + 0.7) / 1.4))
            let depthBright: Float = 0.78 + 0.34 * depthNorm

            // Shimmer + resting comet accent + voice/burst energy glow
            let shimmer: Float = 0.76 + 0.24 * sin(t * (1.8 + g.speed) + g.phase)
            var cometBoost: Float = 0
            if mood == .resting {
                let dAngle = abs(atan2(sin(g.seedAngle - cometAngle), cos(g.seedAngle - cometAngle)))
                cometBoost = exp(-dAngle * dAngle * 3.5) * 0.25
            }

            let voiceGlow: Float = (mood == .listening || mood == .speaking) ? (audio * 0.52) : 0
            let burstGlow: Float = burstEnergy * 0.45

            var baseAlpha: Float
            switch mood {
            case .disconnected:
                baseAlpha = 0.24
            case .resting:
                baseAlpha = 0.62 + cometBoost
            case .thinking:
                baseAlpha = 0.76
            case .listening, .speaking:
                baseAlpha = 0.72 + voiceGlow
            }
            let alpha = min(1.0, max(0.08, (baseAlpha + burstGlow) * depthBright * shimmer))

            var rgb = palette[g.toneIndex]
            if mood == .disconnected {
                rgb = isDark ? SIMD3(0.56, 0.50, 0.40) : SIMD3(0.45, 0.40, 0.32)
            } else if voiceGlow > 0.15 || burstGlow > 0.2 {
                // Warm champagne highlight under voice peaks or Big Bang burst
                let lift = min(0.45, voiceGlow * 0.4 + burstGlow * 0.35)
                let spark = isDark ? SIMD3<Float>(1.0, 0.94, 0.76) : SIMD3<Float>(0.92, 0.72, 0.24)
                rgb = simd_mix(rgb, spark, SIMD3<Float>(repeating: lift))
            }

            let sizeFactor: Float = (0.78 + 0.44 * depthNorm) * (1.0 + voiceGlow * 0.45 + burstGlow * 0.3)
            let corePx = max(2.0, g.baseSize * sizeFactor * scale)
            let bloomPx = corePx * (isDark ? 3.8 : 2.6)
            let bloomAlpha: Float = isDark
                ? (0.20 + voiceGlow * 0.28 + burstGlow * 0.22)
                : (0.10 + voiceGlow * 0.12)

            outPtr[i] = RookDustPointGPU(
                positionNDC: ndc,
                pointSize: corePx,
                bloomSize: bloomPx,
                color: SIMD4<Float>(rgb.x, rgb.y, rgb.z, alpha),
                bloomAlpha: bloomAlpha
            )
        }
    }

    private func targetPosition(
        for g: Grain,
        time t: Float,
        audio: Float,
        rippleOrigin: SIMD3<Float>,
        cosY: Float,
        sinY: Float,
        cosX: Float,
        sinX: Float
    ) -> SIMD3<Float> {
        switch mood {
        case .resting:
            // Graceful 3D tilted orbital loop with gentle breathing
            let angle = g.seedAngle + t * 0.24 * g.speed
            let breath: Float = 1.0 + 0.045 * sin(t * 1.15 + g.phase * 0.3)
            let r: Float = (0.56 + g.radialJitter * 0.075) * breath
            let x = cos(angle) * r
            let y = sin(angle) * r * 0.92
            let z = sin(angle * 2.0 + t * 0.45) * 0.14 + g.radialJitter * 0.05
            return SIMD3(x, y, z)

        case .listening:
            // Audio-reactive 3D listening orb with ripples from front-upper-right
            let d = g.sphereDir
            let angularDist = acos(max(-1.0, min(1.0, simd_dot(d, rippleOrigin))))
            let ripple = sin(angularDist * 7.0 - t * 9.5) * (0.04 + audio * 0.16)
            let radius: Float = 0.50 + audio * 0.18 + ripple + g.radialJitter * 0.04
            let p = d * radius
            return rotate3D(p, cosY: cosY, sinY: sinY, cosX: cosX, sinX: sinX)

        case .thinking:
            // Rotating 3D crystalline lattice gently breathing
            let pulse: Float = 1.0 + 0.06 * sin(t * 2.6 + g.phase)
            let p = g.latticePos * pulse
            return rotate3D(p, cosY: cosY, sinY: sinY, cosX: cosX, sinX: sinX)

        case .speaking:
            // Pulsing 3D voice sphere undulating with real playback amplitude
            let d = g.sphereDir
            let harmonic = sin(d.y * 5.0 - t * 7.5 + g.phase * 0.4) * (0.045 + audio * 0.14)
                + cos(d.x * 4.0 + t * 5.5) * (0.025 + audio * 0.08)
            let radius: Float = 0.48 + audio * 0.20 + harmonic + g.radialJitter * 0.035
            let p = d * radius
            return rotate3D(p, cosY: cosY, sinY: sinY, cosX: cosX, sinX: sinX)

        case .disconnected:
            // Slow dim drifting ring
            let angle = g.seedAngle + t * 0.06
            let r: Float = 0.50 + g.radialJitter * 0.14
            return SIMD3(cos(angle) * r, sin(angle) * r, g.radialJitter * 0.08)
        }
    }

    private func rotate3D(
        _ p: SIMD3<Float>,
        cosY: Float,
        sinY: Float,
        cosX: Float,
        sinX: Float
    ) -> SIMD3<Float> {
        let x1 = p.x * cosY + p.z * sinY
        let z1 = -p.x * sinY + p.z * cosY
        let y2 = p.y * cosX - z1 * sinX
        let z2 = p.y * sinX + z1 * cosX
        return SIMD3(x1, y2, z2)
    }

    /// Analytic 2D divergence-free curl of a smooth multi-octave stream function `psi(x, y, t)`.
    private func curlField(x: Float, y: Float, t: Float) -> SIMD2<Float> {
        let dPsiDy = cos(y * 1.3 + t) * 1.3 * sin(x * 1.1 - t * 0.7)
            - sin(y * 2.1 - t * 1.1) * 2.1 * 0.45
        let dPsiDx = sin(y * 1.3 + t) * cos(x * 1.1 - t * 0.7) * 1.1
            + cos(x * 1.9 + t * 0.9) * 1.9 * 0.45
        return SIMD2(dPsiDy, -dPsiDx)
    }

    private func makePipeline(
        device: MTLDevice,
        library: MTLLibrary,
        vertex: String,
        fragment: String,
        pixelFormat: MTLPixelFormat,
        additive: Bool
    ) -> MTLRenderPipelineState? {
        guard let vFunc = library.makeFunction(name: vertex),
              let fFunc = library.makeFunction(name: fragment) else {
            return nil
        }
        let desc = MTLRenderPipelineDescriptor()
        desc.vertexFunction = vFunc
        desc.fragmentFunction = fFunc
        desc.colorAttachments[0].pixelFormat = pixelFormat
        desc.colorAttachments[0].isBlendingEnabled = true
        desc.colorAttachments[0].rgbBlendOperation = .add
        desc.colorAttachments[0].alphaBlendOperation = .add
        desc.colorAttachments[0].sourceRGBBlendFactor = .sourceAlpha
        desc.colorAttachments[0].sourceAlphaBlendFactor = .sourceAlpha
        if additive {
            desc.colorAttachments[0].destinationRGBBlendFactor = .one
            desc.colorAttachments[0].destinationAlphaBlendFactor = .oneMinusSourceAlpha
        } else {
            desc.colorAttachments[0].destinationRGBBlendFactor = .oneMinusSourceAlpha
            desc.colorAttachments[0].destinationAlphaBlendFactor = .oneMinusSourceAlpha
        }
        return try? device.makeRenderPipelineState(descriptor: desc)
    }

    /// Mirrors desktop Rook's `_deepen(rgb)` in `overlay.py`: preserves hue & saturation while scaling HLS lightness.
    private static func deepenHLS(_ rgb: SIMD3<Float>, factor: Float) -> SIMD3<Float> {
        let r = rgb.x, g = rgb.y, b = rgb.z
        let maxC = max(r, max(g, b))
        let minC = min(r, min(g, b))
        let l = (maxC + minC) * 0.5
        let delta = maxC - minC
        guard delta > 1e-5 else {
            let v = l * factor
            return SIMD3(v, v, v)
        }
        let s = delta / (1.0 - abs(2.0 * l - 1.0))
        var h: Float
        if maxC == r {
            h = ((g - b) / delta).truncatingRemainder(dividingBy: 6.0)
        } else if maxC == g {
            h = (b - r) / delta + 2.0
        } else {
            h = (r - g) / delta + 4.0
        }
        h /= 6.0
        if h < 0 { h += 1.0 }

        let newL = l * factor
        let c = (1.0 - abs(2.0 * newL - 1.0)) * s
        let x = c * (1.0 - abs((h * 6.0).truncatingRemainder(dividingBy: 2.0) - 1.0))
        let m = newL - c * 0.5
        let sector = Int(floor(h * 6.0)) % 6
        let (rr, gg, bb): (Float, Float, Float)
        switch sector {
        case 0: (rr, gg, bb) = (c, x, 0)
        case 1: (rr, gg, bb) = (x, c, 0)
        case 2: (rr, gg, bb) = (0, c, x)
        case 3: (rr, gg, bb) = (0, x, c)
        case 4: (rr, gg, bb) = (x, 0, c)
        default: (rr, gg, bb) = (c, 0, x)
        }
        return SIMD3(rr + m, gg + m, bb + m)
    }
}
