import CoreBluetooth
import Foundation

/// Opt-in CoreBluetooth peripheral advertising a lightweight Rook proximity service UUID.
@MainActor
final class ProximityBeacon: NSObject, ObservableObject {
    static let serviceUUIDString = "7E57C0DE-524F-4F4B-0001-000000000001"
    static let serviceUUID = CBUUID(string: serviceUUIDString)

    @Published var isEnabled = false {
        didSet {
            if isEnabled != oldValue {
                updateAdvertisingState()
            }
        }
    }
    @Published private(set) var isAdvertising = false
    @Published private(set) var stateDescription = "Off"

    private var peripheralManager: CBPeripheralManager?

    private func updateAdvertisingState() {
        if isEnabled {
            if peripheralManager == nil {
                stateDescription = "Starting Bluetooth…"
                peripheralManager = CBPeripheralManager(delegate: self, queue: .main)
            } else {
                startAdvertisingIfPoweredOn()
            }
        } else {
            peripheralManager?.stopAdvertising()
            isAdvertising = false
            stateDescription = "Off"
        }
    }

    private func startAdvertisingIfPoweredOn() {
        guard isEnabled, let manager = peripheralManager else { return }
        guard manager.state == .poweredOn else {
            stateDescription = describe(state: manager.state)
            isAdvertising = false
            return
        }
        if !manager.isAdvertising {
            manager.startAdvertising([
                CBAdvertisementDataServiceUUIDsKey: [Self.serviceUUID],
                CBAdvertisementDataLocalNameKey: "Rook",
            ])
        }
        isAdvertising = true
        stateDescription = "Advertising proximity beacon"
    }

    private func describe(state: CBManagerState) -> String {
        switch state {
        case .poweredOn:
            return isEnabled ? "Advertising proximity beacon" : "Bluetooth ready"
        case .poweredOff:
            return "Bluetooth is off"
        case .unauthorized:
            return "Bluetooth permission denied"
        case .unsupported:
            return "Bluetooth LE unavailable"
        case .resetting:
            return "Bluetooth resetting…"
        case .unknown:
            return "Checking Bluetooth…"
        @unknown default:
            return "Bluetooth unavailable"
        }
    }
}

extension ProximityBeacon: CBPeripheralManagerDelegate {
    nonisolated func peripheralManagerDidUpdateState(_ peripheral: CBPeripheralManager) {
        let state = peripheral.state
        Task { @MainActor [weak self] in
            guard let self else { return }
            self.stateDescription = self.describe(state: state)
            if state == .poweredOn && self.isEnabled {
                self.startAdvertisingIfPoweredOn()
            } else {
                self.isAdvertising = false
            }
        }
    }

    nonisolated func peripheralManagerDidStartAdvertising(_ peripheral: CBPeripheralManager, error: Error?) {
        let errorMessage = error?.localizedDescription
        Task { @MainActor [weak self] in
            guard let self else { return }
            if let errorMessage {
                self.isAdvertising = false
                self.stateDescription = "Beacon error: \(errorMessage)"
            } else if self.isEnabled {
                self.isAdvertising = true
                self.stateDescription = "Advertising proximity beacon"
            }
        }
    }
}
