import AppKit
import Foundation

// Run as the main executable of the locally built .app, not via 'open'.
final class WindowProbe: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var window: NSWindow?
    private var shown = false
    private var elapsed = false

    private func emit(_ name: String) {
        let line = "appkit.\(name):\(CommandLine.arguments[1])\n"
        FileHandle.standardOutput.write(Data(line.utf8))
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard CommandLine.arguments.count == 2,
              Bundle.main.bundleIdentifier == "dev.rocket.WindowProbe",
              !NSScreen.screens.isEmpty else { NSApp.terminate(nil); return }

        let panel = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 410, height: 140),
                             styleMask: [.titled, .closable],
                             backing: .buffered, defer: false)
        panel.title = "Rocket / macOS"
        panel.isReleasedWhenClosed = false
        let label = NSTextField(labelWithString: "Rocket opened a macOS desktop app.")
        label.sizeToFit()
        label.setFrameOrigin(NSPoint(x: (410 - label.frame.width) / 2, y: 60))
        panel.contentView?.addSubview(label)
        window = panel
        panel.delegate = self
        panel.center()
        NSApp.activate(ignoringOtherApps: true)
        panel.makeKeyAndOrderFront(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 6) {
            NSApp.terminate(nil) // No close proof if the GUI never became visible.
        }
    }

    func windowDidBecomeKey(_ notification: Notification) { checkVisibility() }
    func windowDidChangeOcclusionState(_ notification: Notification) { checkVisibility() }

    private func checkVisibility() {
        guard !shown, let panel = window, panel.isKeyWindow, panel.isVisible,
              panel.occlusionState.contains(.visible), panel.screen != nil else { return }
        shown = true
        panel.displayIfNeeded()
        emit("visible")
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9) {
            self.elapsed = panel.isVisible && panel.occlusionState.contains(.visible)
            panel.close()
        }
    }

    func windowWillClose(_ notification: Notification) {
        if shown && elapsed { emit("closing") }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }
}

let app = NSApplication.shared
let probe = WindowProbe()
app.delegate = probe
app.setActivationPolicy(.regular)
withExtendedLifetime(probe) { app.run() }
