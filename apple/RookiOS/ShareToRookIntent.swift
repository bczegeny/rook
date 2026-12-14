import AppIntents
import Foundation
import RookCore
import UIKit
import UniformTypeIdentifiers

/// Shares text and/or images directly to Rook via `POST /image` + `POST /command` (`kind: "ask"`).
/// Runs inside the main RookiOS process so it accesses Keychain & UserDefaults with zero App Groups
/// (100% compatible with free personal Apple ID sideloading) and appears in the iOS Share Sheet via Shortcuts.
struct ShareToRookIntent: AppIntent {
    static var title: LocalizedStringResource = "Share to Rook"
    static var description = IntentDescription(
        "Send a photo, screenshot, or text note to Rook on your computer."
    )
    static var openAppWhenRun: Bool = false

    @Parameter(title: "Message")
    var text: String?

    @Parameter(
        title: "Images",
        supportedTypeIdentifiers: ["public.image"]
    )
    var images: [IntentFile]?

    func perform() async throws -> some IntentResult & ProvidesDialog {
        let defaults = UserDefaults.standard
        let lanURL = defaults.string(forKey: "rook.config.lanURL") ?? ""
        let remoteURL = defaults.string(forKey: "rook.config.remoteURL") ?? ""
        let config = RookEndpointConfig(lanBaseURLString: lanURL, remoteBaseURLString: remoteURL)
        let token = KeychainTokenStore().loadToken()

        guard let token, !token.isEmpty, !config.candidateBaseURLs().isEmpty else {
            return .result(dialog: "Open Rook and pair with your computer first.")
        }

        let attachments: [RookImageAttachment] = (images ?? []).compactMap { file in
            Self.prepareImageAttachment(data: file.data, filename: file.filename)
        }

        let trimmedText = (text ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !attachments.isEmpty || !trimmedText.isEmpty else {
            return .result(dialog: "Nothing to share with Rook.")
        }

        let client = RookClient(config: config, deviceToken: token)
        _ = try await client.shareToRook(
            images: attachments,
            caption: trimmedText,
            voice: true
        )

        if attachments.isEmpty {
            return .result(dialog: "Sent to Rook.")
        }
        let noun = attachments.count == 1 ? "image" : "images"
        return .result(dialog: "Shared \(attachments.count) \(noun) with Rook.")
    }

    /// Normalizes arbitrary iOS image data (HEIC/PNG/JPEG) into JPEG ≤ 4 MB for Rook's `POST /image` contract.
    static func prepareImageAttachment(data: Data, filename: String? = nil) -> RookImageAttachment? {
        guard !data.isEmpty else { return nil }
        let maxBytes = 3_800_000

        // Fast-path: already JPEG/PNG/WebP under 4 MB.
        if data.count <= maxBytes, let detected = detectSupportedContentType(data) {
            return RookImageAttachment(data: data, contentType: detected, label: filename ?? "a photo")
        }

        guard let image = UIImage(data: data) else { return nil }
        var scale: CGFloat = 1.0
        var quality: CGFloat = 0.85

        for _ in 0..<5 {
            let targetSize = CGSize(
                width: max(1, floor(image.size.width * scale)),
                height: max(1, floor(image.size.height * scale))
            )
            let renderer = UIGraphicsImageRenderer(size: targetSize)
            let resized = renderer.image { _ in
                image.draw(in: CGRect(origin: .zero, size: targetSize))
            }
            if let jpeg = resized.jpegData(compressionQuality: quality), jpeg.count <= maxBytes {
                return RookImageAttachment(data: jpeg, contentType: "image/jpeg", label: filename ?? "a photo")
            }
            scale *= 0.72
            quality = max(0.45, quality - 0.1)
        }
        return nil
    }

    private static func detectSupportedContentType(_ data: Data) -> String? {
        guard data.count >= 12 else { return nil }
        let bytes = [UInt8](data.prefix(12))
        if bytes[0] == 0xFF && bytes[1] == 0xD8 && bytes[2] == 0xFF {
            return "image/jpeg"
        }
        if bytes[0] == 0x89 && bytes[1] == 0x50 && bytes[2] == 0x4E && bytes[3] == 0x47 {
            return "image/png"
        }
        if bytes[0] == 0x52 && bytes[1] == 0x49 && bytes[2] == 0x46 && bytes[3] == 0x46
            && bytes[8] == 0x57 && bytes[9] == 0x45 && bytes[10] == 0x42 && bytes[11] == 0x50 {
            return "image/webp"
        }
        return nil
    }
}

struct RookAppShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: ShareToRookIntent(),
            phrases: [
                "Share to \(.applicationName)",
                "Send to \(.applicationName)",
            ],
            shortTitle: "Share to Rook",
            systemImageName: "square.and.arrow.up"
        )
    }
}
