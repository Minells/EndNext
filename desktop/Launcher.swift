import AppKit

final class Launcher: NSObject, NSApplicationDelegate {
    private var service: Process?
    private var timer: Timer?
    private var deadline = Date.distantPast
    private var checking = false
    private var didLaunch = false
    private var pendingResult: String?
    private lazy var dataDirectory: URL = {
        if let override = ProcessInfo.processInfo.environment["ENDNEXT_DATA_DIR"] {
            return URL(fileURLWithPath: override, isDirectory: true)
        }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("EndNext", isDirectory: true)
    }()
    private lazy var http: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 0.5
        configuration.connectionProxyDictionary = [:]
        return URLSession(configuration: configuration)
    }()

    func applicationDidFinishLaunching(_ notification: Notification) {
        let menu = NSMenu()
        let endNext = NSMenuItem()
        let application = NSMenu(title: "EndNext")
        application.addItem(withTitle: "Open EndNext", action: #selector(reopen), keyEquivalent: "o").target = self
        application.addItem(withTitle: "Quit EndNext", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        endNext.submenu = application
        menu.addItem(endNext)
        NSApplication.shared.mainMenu = menu
        didLaunch = true
        start()
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        guard let link = urls.last?.absoluteString,
              link.range(of: #"^endnext://result/[0-9a-f]{32}/[0-9a-f]{32}$"#, options: .regularExpression) != nil else { return }
        let parts = link.split(separator: "/").suffix(2)
        guard let project = parts.first, let run = parts.last else { return }
        pendingResult = "#\(project)/1/\(run)"
        if didLaunch { reopen() }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows visible: Bool) -> Bool {
        reopen()
        return false
    }

    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        if let service, service.isRunning { service.terminate() }
    }

    @objc private func reopen() {
        if let service, service.isRunning {
            waitForService()
        } else {
            start()
        }
    }

    private func start() {
        let process = Process()
        process.executableURL = Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/EndNext")
        process.environment = ProcessInfo.processInfo.environment.merging(["ENDNEXT_NO_BROWSER": "1"]) { _, value in value }
        do {
            try process.run()
            service = process
            waitForService()
        } catch {
            showError()
        }
    }

    private func waitForService() {
        timer?.invalidate()
        deadline = Date().addingTimeInterval(20)
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            self?.checkService()
        }
    }

    private func checkService() {
        if Date() >= deadline {
            timer?.invalidate()
            showError()
            return
        }
        guard !checking,
              let raw = try? String(contentsOf: dataDirectory.appendingPathComponent("instance.lock"), encoding: .ascii),
              let port = UInt16(raw.trimmingCharacters(in: .whitespacesAndNewlines)),
              port > 0, let url = URL(string: "http://127.0.0.1:\(port)/health") else { return }
        checking = true
        http.dataTask(with: url) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                self.checking = false
                guard (response as? HTTPURLResponse)?.statusCode == 200,
                      let data,
                      let value = (try? JSONSerialization.jsonObject(with: data)) as? [String: String],
                      value["application"] == "EndNext",
                      let window = URL(string: "http://127.0.0.1:\(port)/\(self.pendingResult ?? "")") else { return }
                self.timer?.invalidate()
                self.pendingResult = nil
                NSWorkspace.shared.open(window)
            }
        }.resume()
    }

    private func showError() {
        let alert = NSAlert()
        alert.messageText = "EndNext could not open"
        alert.informativeText = "Quit EndNext and reopen it. Check whether the application can write its local data directory."
        alert.runModal()
    }
}

let app = NSApplication.shared
let launcher = Launcher()
app.setActivationPolicy(.regular)
app.delegate = launcher
app.run()
