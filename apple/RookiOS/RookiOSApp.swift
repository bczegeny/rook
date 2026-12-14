import SwiftUI

@main
struct RookiOSApp: App {
    @StateObject private var model = RookCompanionViewModel()

    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
                .onOpenURL { url in
                    model.handleIncomingURL(url)
                }
        }
    }
}
