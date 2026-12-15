import SwiftUI
import UIKit
import WebKit
import FamilyGiftingKit

struct SessionWebView: View {
    private let origin: URL
    private let path: String
    @State private var credential: SessionCredential
    private let isPreview: Bool
    private let recover: @MainActor (WebSessionIssue, SessionCredential) async -> WebRecoveryResult

    init(
        origin: URL,
        path: String,
        credential: SessionCredential,
        isPreview: Bool = false,
        recover: @escaping @MainActor (WebSessionIssue, SessionCredential) async -> WebRecoveryResult
    ) {
        self.origin = origin
        self.path = path
        _credential = State(initialValue: credential)
        self.isPreview = isPreview
        self.recover = recover
    }

    var body: some View {
        if isPreview {
            ContentUnavailableView("Available when connected", systemImage: "wifi.slash")
        } else {
            let presented = credential
            let session = WebSession(origin: origin, path: path, token: presented.accessToken, expiresAt: presented.expiresAt)
            SessionPage(session: session) { issue in
                let result = await recover(issue, presented)
                if !Task.isCancelled, case .recovered(let next) = result { credential = next }
                return result
            }
                .id(session)
        }
    }
}

enum WebSessionIssue: Equatable {
    case expired, unauthorized, logout
}

enum WebRecoveryResult: Equatable {
    case recovered(SessionCredential)
    case retry, blocked
}

private struct WebSession: Hashable {
    let origin: URL
    let path: String
    let token: String
    let expiresAt: Date

    var destination: URL? {
        guard path.hasPrefix("/"),
              let destination = URL(string: path, relativeTo: origin)?.absoluteURL,
              contains(destination)
        else { return nil }
        return destination
    }

    func contains(_ url: URL?) -> Bool {
        guard let url,
              let scheme = origin.scheme?.lowercased(),
              scheme == "https" || scheme == "http",
              scheme == url.scheme?.lowercased(),
              let host = origin.host?.lowercased(), !host.isEmpty,
              host == url.host?.lowercased(),
              origin.user == nil, origin.password == nil,
              url.user == nil, url.password == nil
        else { return false }
        let defaultPort = scheme == "https" ? 443 : 80
        return (origin.port ?? defaultPort) == (url.port ?? defaultPort)
    }

    func isAPI(_ url: URL) -> Bool {
        contains(url) && (url.path == "/api" || url.path.hasPrefix("/api/"))
    }
}

private enum PagePhase: Equatable {
    case loading
    case loaded
    case failed(String)
    case recovering(WebSessionIssue)
    case retryRecovery(WebSessionIssue)
    case blocked

    var isBrowsing: Bool { self == .loading || self == .loaded }
}

@MainActor
final class DictationRequest: ObservableObject, Identifiable {
    let id: UUID
    let url: URL
    @Published private(set) var isPresenting = false
    private var finished = false
    private var reply: CheckedContinuation<String?, Never>?
    private var expiryTask: Task<Void, Never>?

    init(id: UUID, url: URL) {
        self.id = id
        self.url = url
    }

    func present(_ show: () -> Void) async -> String? {
        await withCheckedContinuation { reply in
            guard !finished, self.reply == nil else {
                reply.resume(returning: nil)
                return
            }
            self.reply = reply
            isPresenting = true
            show()
        }
    }

    func cancelAtExpiry(_ expiry: Date, cancel: @escaping @MainActor () -> Void) {
        expiryTask = Task {
            var remaining = expiry.timeIntervalSinceNow
            while remaining > 0 {
                do { try await Task.sleep(for: .seconds(remaining)) }
                catch { return }
                remaining = expiry.timeIntervalSinceNow
            }
            if !Task.isCancelled { cancel() }
        }
    }

    func finish(_ text: String?) {
        guard !finished else { return }
        finished = true
        expiryTask?.cancel()
        expiryTask = nil
        isPresenting = false
        let continuation = reply
        reply = nil
        continuation?.resume(returning: text)
    }
}

private struct SessionPage: View {
    let session: WebSession
    let recover: @MainActor (WebSessionIssue) async -> WebRecoveryResult

    @State private var phase = PagePhase.loading
    @State private var dictation: DictationRequest?

    var body: some View {
        ZStack {
            if phase.isBrowsing {
                WebPage(session: session, phase: $phase, dictation: $dictation)
                    .opacity(phase == .loaded ? 1 : 0)
                    .allowsHitTesting(phase == .loaded)
                    .accessibilityHidden(phase != .loaded)
            }

            switch phase {
            case .loading:
                ProgressView("Loading page…")
            case .loaded:
                EmptyView()
            case .failed(let detail):
                ContentUnavailableView {
                    Label("Couldn’t open this page", systemImage: "exclamationmark.circle")
                } description: {
                    Text(detail)
                } actions: {
                    Button("Retry") { phase = .loading }
                    .buttonStyle(.bordered)
                }
            case .recovering:
                ProgressView("Checking your session…")
            case .retryRecovery(let issue):
                ContentUnavailableView {
                    Label("Couldn’t reconnect", systemImage: "wifi.slash")
                } description: {
                    Text("Check your connection and try again.")
                } actions: {
                    Button("Retry") { phase = .recovering(issue) }
                        .buttonStyle(.bordered)
                }
            case .blocked:
                ContentUnavailableView("Web session unavailable", systemImage: "lock")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .sheet(item: Binding(get: { dictation }, set: { [presented = dictation] next in
            if next == nil, let presented { finish(presented, text: nil) }
        })) { request in
            DictationPresentation(request: request) { finish(request, text: $0) }
        }
        .onChange(of: phase) {
            if phase != .loaded { cancelDictation() }
        }
        .onDisappear { cancelDictation() }
        .task(id: phase) { [phase] in
            guard case .recovering(let issue) = phase else { return }
            let result = await recover(issue)
            guard !Task.isCancelled else { return }
            switch result {
            case .recovered(let next):
                // A new credential replaces this page. The same one only needs a reload.
                if next.accessToken == session.token, next.expiresAt == session.expiresAt { self.phase = .loading }
            case .retry: self.phase = .retryRecovery(issue)
            case .blocked: self.phase = .blocked
            }
        }
    }

    private func cancelDictation() {
        if let request = dictation { finish(request, text: nil) }
    }

    private func finish(_ request: DictationRequest, text: String?) {
        request.finish(text)
        if dictation === request { dictation = nil }
    }
}

private struct DictationPresentation: View {
    @ObservedObject var request: DictationRequest
    let finish: (String?) -> Void

    var body: some View {
        if request.isPresenting {
            ChatDictationSheet { finish($0) }
                .onDisappear { finish(nil) }
        }
    }
}

private struct WebPage: UIViewRepresentable {
    let session: WebSession
    @Binding var phase: PagePhase
    @Binding var dictation: DictationRequest?

    func makeCoordinator() -> Coordinator {
        Coordinator(session: session, phase: $phase, dictation: $dictation)
    }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        return context.coordinator.makeWebView(configuration: configuration)
    }

    func updateUIView(_ webView: WKWebView, context: Context) {}

    static func dismantleUIView(_ webView: WKWebView, coordinator: Coordinator) {
        coordinator.tearDown(webView)
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, WKScriptMessageHandlerWithReply {
        private static let loadError = "Check your connection and try again."
        private static let registrationError = "Registration is unavailable in the app."

        private let session: WebSession
        private let phase: Binding<PagePhase>
        private let dictation: Binding<DictationRequest?>
        private weak var activeWebView: WKWebView?
        private var initialLoad: Task<Void, Never>?
        private var activeRequest: DictationRequest?
        init(session: WebSession, phase: Binding<PagePhase>, dictation: Binding<DictationRequest?>) {
            self.session = session
            self.phase = phase
            self.dictation = dictation
        }

        func makeWebView(configuration: WKWebViewConfiguration) -> WKWebView {
            let content = configuration.userContentController
            let script = WebSessionScript.source(origin: session.origin, token: session.token, expiresAt: session.expiresAt)
            if let script {
                content.add(self, name: WebSessionScript.bridge)
                content.addScriptMessageHandler(self, contentWorld: .page, name: WebSessionScript.dictationBridge)
                content.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
            }

            let webView = WKWebView(frame: .zero, configuration: configuration)
            activeWebView = webView
            webView.navigationDelegate = self
            webView.uiDelegate = self

            initialLoad = Task { [weak self, weak webView] in
                guard let self, let webView, !Task.isCancelled else { return }
                guard !session.token.isEmpty, session.expiresAt > Date() else {
                    recoverSession(.expired)
                    return
                }
                guard script != nil, let destination = session.destination else {
                    phase.wrappedValue = .failed(Self.loadError)
                    return
                }
                webView.load(URLRequest(url: destination))
            }
            return webView
        }

        func tearDown(_ webView: WKWebView) {
            initialLoad?.cancel()
            cancelDictation()
            activeWebView = nil
            webView.navigationDelegate = nil
            webView.uiDelegate = nil
            webView.stopLoading()
            webView.configuration.userContentController.removeScriptMessageHandler(forName: WebSessionScript.bridge)
            webView.configuration.userContentController.removeScriptMessageHandler(forName: WebSessionScript.dictationBridge, contentWorld: .page)
            webView.configuration.userContentController.removeAllUserScripts()
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
            guard webView === activeWebView, phase.wrappedValue.isBrowsing,
                  let url = action.request.url
            else { return .cancel }
            let targetsPage = action.targetFrame?.isMainFrame != false
            guard session.contains(url) else {
                if targetsPage {
                    openExternalLink(url, action: action)
                    if phase.wrappedValue == .loading { phase.wrappedValue = .failed(Self.loadError) }
                }
                return .cancel
            }
            return blocksAuthPage(url, targetsPage: targetsPage) ? .cancel : .allow
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigation: WKNavigationResponse) async -> WKNavigationResponsePolicy {
            guard webView === activeWebView, phase.wrappedValue.isBrowsing else { return .cancel }
            guard let url = navigation.response.url, session.contains(url) else {
                if navigation.isForMainFrame { phase.wrappedValue = .failed(Self.loadError) }
                return .cancel
            }
            guard !blocksAuthPage(url, targetsPage: navigation.isForMainFrame) else { return .cancel }
            if navigation.isForMainFrame,
               let response = navigation.response as? HTTPURLResponse,
               response.statusCode >= 400 {
                // Main-frame loads have no injected Authorization header. Authenticated
                // API responses are handled by the script after document bootstrap.
                phase.wrappedValue = .failed(Self.loadError)
                return .cancel
            }
            return .allow
        }

        func webView(
            _ webView: WKWebView,
            createWebViewWith configuration: WKWebViewConfiguration,
            for action: WKNavigationAction,
            windowFeatures: WKWindowFeatures
        ) -> WKWebView? {
            guard webView === activeWebView, phase.wrappedValue.isBrowsing, action.targetFrame == nil,
                  action.sourceFrame.isMainFrame, session.contains(action.sourceFrame.request.url),
                  let url = action.request.url
            else { return nil }

            if session.contains(url) {
                if !blocksAuthPage(url, targetsPage: true) { webView.load(action.request) }
            } else {
                openExternalLink(url, action: action)
            }
            return nil
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            guard webView === activeWebView, phase.wrappedValue.isBrowsing else { return }
            cancelDictation()
            phase.wrappedValue = .loading
        }

        func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
            if webView === activeWebView { cancelDictation() }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            if webView === activeWebView, phase.wrappedValue == .loading { phase.wrappedValue = .loaded }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if webView === activeWebView { showLoadFailure(error) }
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            if webView === activeWebView { showLoadFailure(error) }
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            guard webView === activeWebView, phase.wrappedValue.isBrowsing else { return }
            cancelDictation()
            phase.wrappedValue = .failed(Self.loadError)
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard phase.wrappedValue.isBrowsing, let activeWebView, message.webView === activeWebView,
                  message.name == WebSessionScript.bridge, message.frameInfo.isMainFrame,
                  session.contains(message.frameInfo.request.url),
                  let payload = message.body as? [String: String], let event = payload["event"]
            else { return }

            switch event {
            case "unauthorized":
                guard let location = payload["url"], let url = URL(string: location), session.isAPI(url) else { return }
                recoverSession(.unauthorized)
            case "expired":
                recoverSession(.expired)
            case "logout":
                recoverSession(.logout)
            case "unavailable":
                phase.wrappedValue = .failed(Self.loadError)
            case "login", "accountChanged":
                phase.wrappedValue = .blocked
            case "register":
                phase.wrappedValue = .failed(Self.registrationError)
            default:
                break
            }
        }

        // WebKit returns the value to the requesting document's Promise.
        // Opening this sheet never starts the microphone; recording requires a native tap.
        func userContentController(_ userContentController: WKUserContentController,
                                   didReceive message: WKScriptMessage) async -> (Any?, String?) {
            guard message.name == WebSessionScript.dictationBridge,
                  let payload = message.body as? [String: String], let action = payload["action"],
                  let id = payload["id"].flatMap(UUID.init(uuidString:)),
                  message.frameInfo.isMainFrame, session.contains(message.frameInfo.request.url),
                  let webView = message.webView, webView === activeWebView
            else { return (NSNull(), nil) }

            if action == "cancel" {
                if activeRequest?.id == id { cancelDictation() }
                return (NSNull(), nil)
            }
            guard action == "compose", activeRequest == nil, let url = webView.url, canDictate(in: webView)
            else { return (NSNull(), nil) }
            let request = DictationRequest(id: id, url: url)
            activeRequest = request
            request.cancelAtExpiry(session.expiresAt) { [weak self, weak request] in
                guard let self, let request, activeRequest === request else { return }
                cancelDictation()
            }
            defer {
                if activeRequest === request { cancelDictation() }
            }
            guard await ownsRequest(request, in: webView) else { return (NSNull(), nil) }
            let text = await request.present { dictation.wrappedValue = request }
            guard let text, await ownsRequest(request, in: webView) else { return (NSNull(), nil) }
            return (text, nil)
        }

        private func ownsRequest(_ request: DictationRequest, in webView: WKWebView) async -> Bool {
            guard !Task.isCancelled, activeRequest === request, canDictate(in: webView),
                  webView.url == request.url
            else { return false }
            // Verify the nonce against the live document and its current credential. The frame
            // metadata on the original message can survive a same-document history transition.
            let current = try? await webView.callAsyncJavaScript(
                "return window.confettiDictation?.ownsRequest(id) === true",
                arguments: ["id": request.id.uuidString.lowercased()],
                in: nil,
                contentWorld: .page
            ) as? Bool
            return !Task.isCancelled && current == true && activeRequest === request &&
                canDictate(in: webView) && webView.url == request.url
        }

        private func cancelDictation() {
            guard let request = activeRequest else { return }
            activeRequest = nil
            request.finish(nil)
            if dictation.wrappedValue === request { dictation.wrappedValue = nil }
        }

        private func canDictate(in webView: WKWebView) -> Bool {
            guard webView === activeWebView, phase.wrappedValue == .loaded,
                  session.expiresAt > Date(), let url = webView.url, session.contains(url),
                  url.path == "/chat" || url.path == "/chat/",
                  url.scheme == "https" || ["localhost", "127.0.0.1", "::1"].contains(url.host ?? "")
            else { return false }
            return true
        }

        private func openExternalLink(_ url: URL, action: WKNavigationAction) {
            guard action.sourceFrame.isMainFrame, session.contains(action.sourceFrame.request.url),
                  action.navigationType == .linkActivated || action.targetFrame == nil,
                  action.request.httpMethod == "GET",
                  let scheme = url.scheme?.lowercased(), scheme == "https" || scheme == "http",
                  url.host != nil, url.user == nil, url.password == nil
            else { return }
            UIApplication.shared.open(url)
        }

        private func blocksAuthPage(_ url: URL, targetsPage: Bool) -> Bool {
            switch url.path.split(separator: "/").first {
            case "login":
                if targetsPage { phase.wrappedValue = .blocked }
                return true
            case "register":
                if targetsPage { phase.wrappedValue = .failed(Self.registrationError) }
                return true
            default:
                return false
            }
        }

        private func recoverSession(_ issue: WebSessionIssue) {
            guard phase.wrappedValue.isBrowsing, activeWebView != nil else { return }
            cancelDictation()
            phase.wrappedValue = .recovering(issue)
        }

        private func showLoadFailure(_ error: Error) {
            let underlying = error as NSError
            guard phase.wrappedValue == .loading,
                  !(underlying.domain == NSURLErrorDomain && underlying.code == NSURLErrorCancelled)
            else { return }
            phase.wrappedValue = .failed(Self.loadError)
        }
    }
}

enum WebSessionScript {
    static let bridge = "familyGiftingSession"
    static let dictationBridge = "confettiCompose"

    static func source(origin: URL, token: String, expiresAt: Date) -> String? {
        let milliseconds = expiresAt.timeIntervalSince1970 * 1_000
        guard let expiry = Int64(exactly: milliseconds.rounded(.down)),
              let json = try? JSONEncoder().encode([
                  "origin": origin.absoluteString,
                  "token": token,
                  "expiry": String(expiry),
              ])
        else { return nil }

        return """
        (() => {
            const session = \(String(decoding: json, as: UTF8.self));
            const origin = new URL(session.origin).origin;
            if (window !== window.top || location.origin !== origin) return;

            const notify = (event, url = "") => {
                window.webkit?.messageHandlers?.\(Self.bridge)?.postMessage({ event, url });
            };
            const bridge = window.webkit?.messageHandlers?.\(Self.dictationBridge);
            let pending = null;
            const ownsCredential = () => Date.now() < Number(session.expiry)
                && localStorage.getItem("auth_token") === session.token
                && localStorage.getItem("auth_token_expiry") === session.expiry
                && !sessionStorage.getItem("confetti_recipient_preview");
            const ownsRequest = id => pending !== null && pending.id === id && pending.url === location.href && ownsCredential();
            const cancelDictation = (id = pending?.id) => {
                if (!pending || id !== pending.id) return;
                clearInterval(pending.watch);
                pending = null;
                bridge.postMessage({ action: "cancel", id }).catch(() => {});
            };
            if (bridge) Object.defineProperty(window, "confettiDictation", {
                value: Object.freeze({
                    ownsRequest,
                    cancel: cancelDictation,
                    async compose(id) {
                        if (pending || !ownsCredential() || !["/chat", "/chat/"].includes(location.pathname)) return null;
                        const request = { id, url: location.href, watch: setInterval(() => {
                            if (!ownsRequest(id)) cancelDictation(id);
                        }, 100) };
                        pending = request;
                        try {
                            const text = await bridge.postMessage({ action: "compose", id });
                            return ownsRequest(id) ? text : null;
                        } finally {
                            if (pending === request) {
                                clearInterval(request.watch);
                                pending = null;
                            }
                        }
                    },
                }),
            });
            const clearToken = () => {
                cancelDictation();
                localStorage.removeItem("auth_token");
                localStorage.removeItem("auth_token_expiry");
            };
            const storedToken = () => localStorage.getItem("auth_token");
            const previewing = () => sessionStorage.getItem("confetti_recipient_preview") !== null;
            const differentAccount = () => storedToken() !== null && storedToken() !== session.token;
            const expired = () => Date.now() >= Number(session.expiry);
            let signOutClick = false;
            let logoutReported = false;
            const reportLogout = () => {
                if (!logoutReported) {
                    logoutReported = true;
                    notify("logout");
                }
            };
            const authRoute = value => {
                try {
                    const url = new URL(value, document.baseURI);
                    if (url.origin !== origin) return null;
                    const route = decodeURI(url.pathname).split("/").filter(Boolean)[0];
                    return route === "login" || route === "register" ? route : null;
                } catch {
                    return null;
                }
            };
            const blockAuthRoute = value => {
                const route = authRoute(value);
                if (!route) return false;
                if (route !== "login") notify(route);
                else if (signOutClick && storedToken() === null) reportLogout();
                else if (differentAccount() || previewing()) notify("accountChanged");
                else if (expired()) notify("expired");
                else notify("login");
                return true;
            };
            if (blockAuthRoute(location.href)) return;
            if (differentAccount()) {
                notify("accountChanged");
                return;
            }
            if (expired()) {
                clearToken();
                notify("expired");
                return;
            }
            localStorage.setItem("auth_token", session.token);
            localStorage.setItem("auth_token_expiry", session.expiry);

            // Both web menus clear the token synchronously when their Sign out button is activated.
            // A login redirect on its own can also mean a failed auth check.
            window.addEventListener("click", event => {
                const button = event.target?.closest?.("button");
                if (!event.isTrusted || button?.textContent.trim() !== "Sign out" || storedToken() !== session.token) return;
                signOutClick = true;
                setTimeout(() => {
                    if (storedToken() === null) reportLogout();
                    signOutClick = false;
                }, 0);
            }, true);

            // Next.js routes can change without a WebKit navigation delegate callback.
            for (const method of ["pushState", "replaceState"]) {
                const updateHistory = history[method];
                history[method] = function(state, title, url) {
                    if (url != null && blockAuthRoute(url)) return;
                    const previous = location.href;
                    const result = Reflect.apply(updateHistory, this, arguments);
                    if (method === "pushState" || location.href !== previous) cancelDictation();
                    return result;
                };
            }
            window.addEventListener("popstate", () => {
                cancelDictation();
                blockAuthRoute(location.href);
            });
            window.addEventListener("hashchange", () => cancelDictation());
            window.addEventListener("pagehide", () => cancelDictation());
            window.addEventListener("storage", () => {
                if (pending && !ownsCredential()) cancelDictation();
            });

            const apiURL = value => {
                try {
                    const url = new URL(value, document.baseURI);
                    if (url.origin !== origin || url.username || url.password) return null;
                    return url.pathname === "/api" || url.pathname.startsWith("/api/") ? url : null;
                } catch {
                    return null;
                }
            };
            const reportUnauthorized = (status, url) => {
                if (status !== 401 || !url) return;
                const endpoint = apiURL(url);
                if (!endpoint) return;
                if (differentAccount() || previewing()) {
                    notify("accountChanged");
                    return;
                }
                if (storedToken() !== session.token) return;
                clearToken();
                notify("unauthorized", endpoint.origin + endpoint.pathname);
            };

            // Require both the original request and its final response to stay within the API.
            const fetch = window.fetch;
            window.fetch = function(input) {
                const requestedAPI = apiURL(input instanceof Request ? input.url : input);
                const validatesSession = requestedAPI?.pathname === "/api/v1/auth/me";
                return Reflect.apply(fetch, this, arguments).then(response => {
                    if (requestedAPI) reportUnauthorized(response.status, response.url);
                    if (validatesSession && response.status !== 401 && !response.ok) notify("unavailable");
                    return response;
                }, error => {
                    if (validatesSession) notify("unavailable");
                    throw error;
                });
            };

            const requestScopes = new WeakMap();
            const open = XMLHttpRequest.prototype.open;
            XMLHttpRequest.prototype.open = function(method, url) {
                const result = Reflect.apply(open, this, arguments);
                if (!requestScopes.has(this)) {
                    this.addEventListener("loadend", function() {
                        if (requestScopes.get(this)) reportUnauthorized(this.status, this.responseURL);
                    });
                }
                requestScopes.set(this, apiURL(url));
                return result;
            };
        })();
        """
    }
}
