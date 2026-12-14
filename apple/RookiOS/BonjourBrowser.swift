import Foundation
import RookCore

/// Discovers `_rook._tcp` Bonjour/mDNS services on the local Wi-Fi network for zero-config LAN pairing & IP updates.
@MainActor
final class BonjourBrowser: NSObject, ObservableObject {
    @Published private(set) var discoveredServices: [RookBonjourService] = []
    @Published private(set) var isSearching = false

    private let browser = NetServiceBrowser()
    private var resolvingServices: [NetService] = []
    private var resolvedByName: [String: RookBonjourService] = [:]

    var onServicesChanged: (([RookBonjourService]) -> Void)?

    override init() {
        super.init()
        browser.delegate = self
    }

    func start() {
        guard !isSearching else { return }
        isSearching = true
        browser.searchForServices(ofType: "_rook._tcp.", inDomain: "local.")
    }

    func stop() {
        guard isSearching else { return }
        browser.stop()
        for service in resolvingServices {
            service.stop()
            service.delegate = nil
        }
        resolvingServices.removeAll()
        isSearching = false
    }

    private func publishSorted() {
        let sorted = resolvedByName.values.sorted { lhs, rhs in
            if lhs.scheme != rhs.scheme {
                return lhs.scheme == "https"
            }
            return lhs.name.localizedCaseInsensitiveCompare(rhs.name) == .orderedAscending
        }
        discoveredServices = sorted
        onServicesChanged?(sorted)
    }
}

extension BonjourBrowser: NetServiceBrowserDelegate {
    nonisolated func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        Task { @MainActor in
            service.delegate = self
            self.resolvingServices.append(service)
            service.resolve(withTimeout: 5.0)
        }
    }

    nonisolated func netServiceBrowser(_ browser: NetServiceBrowser, didRemove service: NetService, moreComing: Bool) {
        let name = service.name
        Task { @MainActor in
            self.resolvedByName.removeValue(forKey: name)
            self.resolvingServices.removeAll { $0.name == name }
            self.publishSorted()
        }
    }

    nonisolated func netServiceBrowserDidStopSearch(_ browser: NetServiceBrowser) {
        Task { @MainActor in
            self.isSearching = false
        }
    }
}

extension BonjourBrowser: NetServiceDelegate {
    nonisolated func netServiceDidResolveAddress(_ sender: NetService) {
        let name = sender.name
        let host = sender.hostName ?? ""
        let port = sender.port
        let txtData = sender.txtRecordData()
        let txtDict = txtData.map { NetService.dictionary(fromTXTRecord: $0) } ?? [:]
        let scheme: String = {
            if let raw = txtDict["scheme"], let value = String(data: raw, encoding: .utf8) {
                return value.lowercased() == "http" ? "http" : "https"
            }
            return port == 47327 ? "https" : "http"
        }()

        Task { @MainActor in
            guard !host.isEmpty, port > 0 else { return }
            let item = RookBonjourService(name: name, host: host, port: port, scheme: scheme)
            self.resolvedByName[name] = item
            self.publishSorted()
        }
    }
}
