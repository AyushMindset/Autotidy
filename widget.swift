// AutoTidy desktop widget: a card pinned to the wallpaper. Clicking it opens the summary page.
// Shows ~/.autotidy/widget.html, reloads it when it changes, and runs the tidy-up every 20 seconds.
import Cocoa
import WebKit

// A borderless window that turns any click into one action (open the summary page).
final class WidgetWindow: NSWindow {
    var onClick: (() -> Void)?
    override func sendEvent(_ event: NSEvent) {
        switch event.type {
        case .leftMouseUp:
            onClick?()
        case .leftMouseDown, .rightMouseDown, .rightMouseUp, .otherMouseDown, .otherMouseUp, .scrollWheel:
            break
        default:
            super.sendEvent(event)
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    var window: WidgetWindow!
    var webView: WKWebView!
    var lastStamp: Date = Date.distantPast
    var tidy: Process? = nil
    let folder: URL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".autotidy")

    func applicationDidFinishLaunching(_ notification: Notification) {
        let rect = NSRect(x: 0, y: 0, width: 300, height: 400)
        window = WidgetWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = NSColor.clear
        window.hasShadow = false
        window.ignoresMouseEvents = false
        window.onClick = { [weak self] in self?.openSummary() }
        window.isReleasedWhenClosed = false
        window.level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.desktopIconWindow)) + 1)
        window.collectionBehavior = [.canJoinAllSpaces, .stationary, .ignoresCycle]

        webView = WKWebView(frame: rect, configuration: WKWebViewConfiguration())
        webView.setValue(false, forKey: "drawsBackground")
        window.contentView = webView

        place()
        window.orderFront(nil)
        check()

        Timer.scheduledTimer(timeInterval: 5.0, target: self, selector: #selector(check), userInfo: nil, repeats: true)
        runTidy()
        Timer.scheduledTimer(timeInterval: 20.0, target: self, selector: #selector(runTidy), userInfo: nil, repeats: true)
        NotificationCenter.default.addObserver(self, selector: #selector(place),
            name: NSApplication.didChangeScreenParametersNotification, object: nil)
    }

    // Top-left of the usable desktop area (visibleFrame already excludes the Dock and menu bar).
    @objc func place() {
        guard let screen = NSScreen.main else { return }
        let area = screen.visibleFrame
        let origin = NSPoint(x: area.minX + 16, y: area.maxY - window.frame.height - 16)
        window.setFrameOrigin(origin)
    }

    // Runs the tidy-up script. Because this app starts it, macOS asks for Desktop/Downloads
    // access in this app's name, and remembers the answer.
    @objc func runTidy() {
        if let running = tidy, running.isRunning { return }
        let script = folder.appendingPathComponent("autotidy.py")
        let log = folder.appendingPathComponent("agent.log")
        if !FileManager.default.fileExists(atPath: log.path) {
            FileManager.default.createFile(atPath: log.path, contents: nil, attributes: nil)
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script.path, "run"]
        if let handle = try? FileHandle(forWritingTo: log) {
            handle.seekToEndOfFile()
            process.standardOutput = handle
            process.standardError = handle
        }
        do {
            try process.run()
            tidy = process
        } catch {
            NSLog("AutoTidy: could not start tidy-up: \(error)")
        }
    }

    func openSummary() {
        let desktop = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Desktop")
        NSWorkspace.shared.open(desktop.appendingPathComponent("AutoTidy Summary.html"))
    }

    @objc func check() {
        let file = folder.appendingPathComponent("widget.html")
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: file.path),
              let stamp = attrs[FileAttributeKey.modificationDate] as? Date else { return }
        if stamp != lastStamp {
            lastStamp = stamp
            webView.loadFileURL(file, allowingReadAccessTo: folder)
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
