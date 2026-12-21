import AppKit
import SwiftUI

/// Keeps the menu-bar panel's top edge under the menu bar while its content
/// changes height. AppKit keeps a window's bottom-left corner fixed when it
/// resizes, so the panel used to slide down, leaving a gap under the menu bar,
/// every time the upload list grew or shrank. MenuBarExtra also doesn't
/// always shrink the window when the content gets shorter, which left empty,
/// see-through space above the panel: the window is sized to contentHeight.
struct PanelTopPin: NSViewRepresentable {
    var contentHeight: CGFloat = 0

    func makeNSView(context: Context) -> PinView { PinView() }
    func updateNSView(_ nsView: PinView, context: Context) { nsView.fit(height: contentHeight) }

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

        /// Makes the window exactly as tall as its content, top edge kept.
        func fit(height: CGFloat) {
            guard height > 0, let window else { return }
            let frame = window.frame
            guard abs(frame.height - height) > 0.5 else { return }
            let top = self.top ?? frame.maxY
            window.setFrame(NSRect(x: frame.minX, y: Self.originY(top: top, height: height),
                                   width: frame.width, height: height), display: true)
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
