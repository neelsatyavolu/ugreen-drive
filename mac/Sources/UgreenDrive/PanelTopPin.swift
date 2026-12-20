import AppKit
import SwiftUI

/// Keeps the menu-bar panel's top edge under the menu bar while its content
/// changes height. AppKit keeps a window's bottom-left corner fixed when it
/// resizes, so the panel used to slide down, leaving a gap under the menu bar,
/// every time the upload list grew or shrank.
struct PanelTopPin: NSViewRepresentable {
    func makeNSView(context: Context) -> PinView { PinView() }
    func updateNSView(_ nsView: PinView, context: Context) {}

    final class PinView: NSView {
        private var top: CGFloat?
        private var observers: [NSObjectProtocol] = []

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            observers.forEach(NotificationCenter.default.removeObserver)
            observers = []
            guard let window else { return }
            let center = NotificationCenter.default
            // Each time the panel opens, macOS places it right under the menu bar: remember that top.
            observers.append(center.addObserver(forName: NSWindow.didBecomeKeyNotification, object: window, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.top = self?.window?.frame.maxY }
            })
            observers.append(center.addObserver(forName: NSWindow.didResizeNotification, object: window, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.keepTop() }
            })
            top = window.frame.maxY
        }

        private func keepTop() {
            guard let window, let top else { return }
            let frame = window.frame
            guard abs(frame.maxY - top) > 0.5 else { return }
            window.setFrameOrigin(NSPoint(x: frame.minX, y: Self.originY(top: top, height: frame.height)))
        }

        /// Bottom-left y that puts a window of `height` with its top at `top`.
        static func originY(top: CGFloat, height: CGFloat) -> CGFloat { top - height }

        deinit { observers.forEach(NotificationCenter.default.removeObserver) }
    }
}
