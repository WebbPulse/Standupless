import SwiftUI
import Capacitor

/// Hosts the app's Capacitor bridge inside the SwiftUI scene.
public struct CapacitorView: UIViewControllerRepresentable {
    /// Creates the app's bridge view controller, which registers the in-app plugins.
    public func makeUIViewController(context: Context) -> CAPBridgeViewController {
        AppViewController()
    }

    /// Leaves the bridge alone: it owns its own state once created.
    public func updateUIViewController(_ vc: CAPBridgeViewController, context: Context) {}
}
