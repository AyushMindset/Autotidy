// AutoTidy desktop widget: a card pinned to the wallpaper. Clicking it opens the summary in a native window.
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

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: WidgetWindow!
    var webView: WKWebView!
    var lastStamp: Date = Date.distantPast
    var tidy: Process? = nil
    var summaryWindow: NSWindow? = nil
    var summaryView: WKWebView? = nil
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

        // Cmd+W closes the summary window (the menu itself is never shown for this kind of app).
        let mainMenu = NSMenu()
        let menuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(NSMenuItem(title: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"))
        menuItem.submenu = windowMenu
        mainMenu.addItem(menuItem)
        NSApp.mainMenu = mainMenu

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

    // Shows the summary in this app's own window instead of the browser.
    func openSummary() {
        let size = NSRect(x: 0, y: 0, width: 980, height: 760)
        if summaryWindow == nil {
            let win = NSWindow(contentRect: size,
                               styleMask: [.titled, .closable, .miniaturizable, .resizable],
                               backing: .buffered, defer: false)
            win.title = "AutoTidy"
            win.isReleasedWhenClosed = false
            win.backgroundColor = NSColor(calibratedRed: 0.027, green: 0.027, blue: 0.051, alpha: 1.0)
            win.minSize = NSSize(width: 560, height: 420)
            let config = WKWebViewConfiguration()
            config.userContentController.add(self, name: "autotidy")
            let view = WKWebView(frame: size, configuration: config)
            view.navigationDelegate = self
            view.setValue(false, forKey: "drawsBackground")
            win.contentView = view
            win.center()
            summaryWindow = win
            summaryView = view
        }
        refreshSummary()
        let file = folder.appendingPathComponent("summary.html")
        summaryView?.loadFileURL(file, allowingReadAccessTo: folder)
        NSApp.activate(ignoringOtherApps: true)
        summaryWindow?.makeKeyAndOrderFront(nil)
    }

    // Rebuilds summary.html so files removed since the last tidy-up show as removed.
    func refreshSummary() {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [folder.appendingPathComponent("autotidy.py").path, "refresh"]
        do {
            try process.run()
            process.waitUntilExit()
        } catch {
            NSLog("AutoTidy: could not refresh the summary: \(error)")
        }
    }

    // The Delete button in the summary: asks first, then moves the file to the Trash (recoverable).
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let rowId = body["id"] as? String,
              let path = body["path"] as? String else { return }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        // Only files AutoTidy sorted, which all live under Downloads or Desktop.
        guard url.path.hasPrefix(home + "/Downloads/") || url.path.hasPrefix(home + "/Desktop/") else { return }

        let alert = NSAlert()
        alert.messageText = "Move \"\(url.lastPathComponent)\" to the Trash?"
        alert.informativeText = "You can put it back from the Trash."
        alert.addButton(withTitle: "Move to Trash")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == NSApplication.ModalResponse.alertFirstButtonReturn else { return }

        do {
            try FileManager.default.trashItem(at: url, resultingItemURL: nil)
            let safeId = String(rowId.filter { $0.isLetter || $0.isNumber })
            summaryView?.evaluateJavaScript("markGone('" + safeId + "')", completionHandler: nil)
        } catch {
            let failure = NSAlert()
            failure.messageText = "Could not move the file to the Trash"
            failure.informativeText = error.localizedDescription
            failure.runModal()
        }
    }

    // A click on a file name in the summary opens that file in its normal Mac app.
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.navigationType == .linkActivated, let url = navigationAction.request.url {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(.allow)
        }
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
