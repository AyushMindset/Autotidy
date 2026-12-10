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
        reloadSummary()
        NSApp.activate(ignoringOtherApps: true)
        summaryWindow?.makeKeyAndOrderFront(nil)
    }

    // Runs autotidy.py with the given arguments and waits for it to finish.
    func runScript(_ arguments: [String]) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [folder.appendingPathComponent("autotidy.py").path] + arguments
        do {
            try process.run()
            process.waitUntilExit()
        } catch {
            NSLog("AutoTidy: could not run \(arguments): \(error)")
        }
    }

    // Rebuilds summary.html so it shows what is on disk right now.
    func refreshSummary() {
        runScript(["refresh"])
    }

    func reloadSummary() {
        refreshSummary()
        summaryView?.loadFileURL(folder.appendingPathComponent("summary.html"), allowingReadAccessTo: folder)
    }

    // Only files AutoTidy sorted, which all live under Downloads or Desktop.
    func safeURL(_ value: Any?) -> URL? {
        guard let path = value as? String else { return nil }
        let url = URL(fileURLWithPath: path).standardizedFileURL
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        if url.path.hasPrefix(home + "/Downloads/") || url.path.hasPrefix(home + "/Desktop/") {
            return url
        }
        return nil
    }

    func confirm(_ question: String, detail: String, button: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = question
        alert.informativeText = detail
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: "Cancel")
        return alert.runModal() == NSApplication.ModalResponse.alertFirstButtonReturn
    }

    func warn(_ title: String, detail: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        alert.runModal()
    }

    // Buttons and clicks in the summary page arrive here.
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any],
              let action = body["action"] as? String else { return }

        if action == "open" {
            // A click on a file name: open it in its normal Mac app.
            guard let url = safeURL(body["path"]) else { return }
            if !NSWorkspace.shared.open(url) {
                warn("Could not open the file", detail: "It may have been moved or deleted.")
            }
        } else if action == "reveal" {
            guard let url = safeURL(body["path"]) else { return }
            NSWorkspace.shared.activateFileViewerSelecting([url])
        } else if action == "folder" {
            let downloads = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads")
            NSWorkspace.shared.open(downloads)
        } else if action == "trash" {
            // Delete buttons: always ask first, and use the Trash so it can be undone.
            let paths = (body["paths"] as? [Any]) ?? []
            let urls = paths.compactMap { safeURL($0) }
            if urls.isEmpty { return }
            let question = urls.count == 1
                ? "Move \"\(urls[0].lastPathComponent)\" to the Trash?"
                : "Move \(urls.count) files to the Trash?"
            if !confirm(question, detail: "You can put them back from the Trash.", button: "Move to Trash") { return }
            var failed = 0
            for url in urls {
                do {
                    try FileManager.default.trashItem(at: url, resultingItemURL: nil)
                } catch {
                    failed += 1
                }
            }
            if failed > 0 {
                warn("\(failed) file(s) could not be moved to the Trash", detail: "They may be open in another app or already gone.")
            }
            reloadSummary()
        } else if action == "command" {
            let commands: [String: [String]] = [
                "tidy": ["run", "--once"], "undo": ["undo"], "pause": ["pause"], "resume": ["resume"],
            ]
            guard let name = body["command"] as? String, let arguments = commands[name] else { return }
            if let question = body["confirm"] as? String, !question.isEmpty {
                if !confirm(question, detail: "", button: "Continue") { return }
            }
            runScript(arguments)
            reloadSummary()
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
