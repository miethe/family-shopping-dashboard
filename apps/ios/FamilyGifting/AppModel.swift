import Foundation
import AuthenticationServices
import Observation
import Network
import CryptoKit
import FamilyGiftingKit
import GiftingExtensions
import WidgetKit
import OSLog

@MainActor @Observable
final class AppModel {
    let client: APIClient
    let fixture: Bool
    var address: String
    var signedIn = false
    var starting = true
    var busy = false
    var error: String?
    var credential: SessionCredential?
    var currentUser: User?
    /// Who this device is signed in as, for shared phones.
    var signedInName: String? { currentUser?.email }
    var pendingIdeas: [PendingIdea] = []
    var showIdeas = false
    var sharedGiftLink: SharedGiftLink?
    private var reviewingGiftLink: UUID?
    private var monitor: NWPathMonitor?
    private var queue: IdeaQueue?
    private let extensions: ExtensionStore?
    private let journalFile: URL?
    private var presentationRevision = 0
    private static let logger = Logger(subsystem: "dev.familygifting.app", category: "Extensions")
    private var offlineUserID: Int?
    private var accountCacheKey: String? {
        credential.map { "ideaAccount:" + address + ":" + SHA256.hash(data: Data($0.accessToken.utf8)).map { String(format: "%02x", $0) }.joined() }
    }
    var canCaptureOffline: Bool { account != nil && !signedIn }
    private var account: String? { (currentUser?.id ?? offlineUserID).map { address + "#" + String($0) } }
    var dashboard: Dashboard?
    var people: [Person] = []
    var gifts: [Gift] = []
    var occasions: [Occasion] = []
    var holidays: [Holiday] = []
    var inbox: IdeaInbox?
    var budget: BudgetMeter?
    var activity: ActivityFeed?
    var christmas = false
    var loaded = false
    var web: WebDestination?
    private var webRecoveryUsed = false
    var native: WebDestination?
    var addIdea = false
    var captureSaved = false
    var settings = false
    var serverOverrideUnlocked = false
    var canEditServerAddress: Bool {
        #if DEBUG
        true
        #else
        serverOverrideUnlocked
        #endif
    }
    var selection = 0
    private var reloading = false
    private var sessionChanging = false
    static let appleEmailSharingPrompt = "At the Apple prompt, choose Share My Email."
    static let appleNotLinkedMessage =
        "This Apple ID isn't linked to a Confetti account yet. Sign in with your email and password to link it. "
        + "A hidden (relay) email can't be matched yet. Choose Share My Email at the Apple prompt or link from Settings after signing in."
    private(set) var appleNeedsPassword = false
    private(set) var appleLinkStatus: AppleLinkStatus?
    private(set) var appleLinkError: String?
    private(set) var updatingAppleLink = false
    private(set) var offerAppleLinkAfterPassword = false
    private var appleNonce: String?
    private var fetchingAppleChallenge = false
    var authorizingWithApple: Bool { appleNonce != nil || fetchingAppleChallenge }
    private var personCursor: Int?
    private var giftCursor: Int?
    private var occasionCursor: Int?

    init(arguments: [String] = ProcessInfo.processInfo.arguments, fixtureClient: APIClient? = nil,
         extensionStore: ExtensionStore? = nil, journalFile: URL? = nil) {
        #if DEBUG
        let isUnitTest = ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] != nil
        let args = isUnitTest && !arguments.contains("--fixture") ? arguments + ["--fixture", "sample"] : arguments
        #else
        let args = arguments
        #endif
        #if DEBUG
        let scenarioIndex = args.firstIndex(of: "--fixture")
        #else
        let scenarioIndex: Int? = nil
        #endif
        let scenario = scenarioIndex.flatMap { args.indices.contains($0 + 1) ? args[$0 + 1] : nil }
        let isFixture = scenarioIndex != nil
        let defaults = UserDefaults.standard
        let storedOverride = defaults.bool(forKey: "serverValidated") ? defaults.string(forKey: "serverAddress") : nil
        let server = isFixture ? .fixture : Self.initialServerAddress(
            override: storedOverride, buildDefault: Bundle.main.object(forInfoDictionaryKey: "ConfettiServerURL") as? String
        )
        fixture = isFixture
        self.journalFile = journalFile
        #if DEBUG && FG_UNSIGNED_EXTENSION_FIXTURES && targetEnvironment(simulator)
        let useSharedStore = isFixture && args.contains("--extension-fixtures")
        #else
        let useSharedStore = !isFixture
        #endif
        extensions = extensionStore ?? (useSharedStore ? ExtensionStore.shared() : nil)
        address = server?.url.absoluteString ?? ""
        if isFixture {
            let lookup = args.firstIndex(of: "--fixture-lookup").flatMap { index in
                args.indices.contains(index + 1) ? GiftLookupAvailability(rawValue: args[index + 1]) : nil
            } ?? .off
            client = fixtureClient ?? APIClient(
                address: .fixture,
                transport: FixtureTransport(scenario: FixtureScenario(rawValue: scenario ?? "sample") ?? .sample,
                                            offlineWrites: args.contains("--offline"), lookupAvailability: lookup),
                tokenStore: MemoryTokenStore(token: scenario == "signin" ? nil : "fixture-token")
            )
        } else {
            client = APIClient(address: server)
        }
    }

    static func initialServerAddress(override: String?, buildDefault: String?) -> ServerAddress? {
        let validated = override.flatMap { try? ServerAddress($0) }
        return validated ?? buildDefault.flatMap { try? ServerAddress($0) }
    }

    func start() async {
        defer { starting = false }
        if !address.isEmpty {
            do {
                credential = try await client.savedCredential()
                offlineUserID = credential?.userID
                if offlineUserID == nil, !fixture, let key = accountCacheKey {
                    offlineUserID = UserDefaults.standard.object(forKey: key) as? Int
                }
                bindExtensions(to: account)
                credential = try await client.usableSession()
                signedIn = credential != nil
                if signedIn { await reload() }
                else { await importSharedIdeas() }
            } catch {
                if account == nil { bindExtensions(to: nil) }
                handle(error)
                await importSharedIdeas()
            }
        } else {
            bindExtensions(to: nil)
        }
        if !fixture {
            let monitor = NWPathMonitor()
            monitor.pathUpdateHandler = { [weak self] path in
                if path.status == .satisfied { Task { @MainActor [weak self] in await self?.resume() } }
            }
            monitor.start(queue: DispatchQueue(label: "idea-reachability"))
            self.monitor = monitor
        }
    }

    func resume() async {
        guard !starting, !sessionChanging, !authorizingWithApple, signedIn || canCaptureOffline else { return }
        if !signedIn {
            do {
                credential = try await client.usableSession()
                signedIn = credential != nil
            } catch { handle(error) }
        }
        if signedIn { await reload() }
        else { await importSharedIdeas() }
    }

    func handle(_ problem: Error) {
        // Requests invalidated by sign-out/server changes are no longer user-visible work.
        if let apiError = problem as? APIError, apiError == .sessionChanged { return }
        if let apiError = problem as? APIError, apiError == .expiredSession {
            let retainedUser = currentUser?.id ?? offlineUserID
            if let account { updateCountdown(nil, for: account) }
            clearData()
            offlineUserID = retainedUser
            signedIn = false
            web = nil; native = nil; showIdeas = false
            error = apiError.localizedDescription
        } else if let apiError = problem as? APIError, apiError.isUnauthorized {
            bindExtensions(to: nil)
            signedIn = false
            credential = nil
            web = nil; native = nil; showIdeas = false
            addIdea = false
            clearData()
            error = "Your session has ended. Sign in to keep planning together."
        } else { error = problem.localizedDescription }
    }

    func authenticate(email: String, password: String, register: Bool) async {
        let shouldLinkApple = appleNeedsPassword && !register
        await authenticate {
            if register { return try await client.register(email: email, password: password) }
            return try await client.login(email: email, password: password)
        }
        if signedIn && shouldLinkApple && appleNeedsPassword {
            appleNeedsPassword = false
            offerAppleLinkAfterPassword = true
            settings = true
        }
    }

    func beginAppleSignIn(linking: Bool = false) async -> String? {
        guard !busy, !sessionChanging, !authorizingWithApple, !updatingAppleLink,
              signedIn == linking, settings == linking else { return nil }
        if linking {
            offerAppleLinkAfterPassword = false
            appleLinkError = nil
        } else {
            appleNeedsPassword = false
        }
        guard !address.isEmpty else {
            error = "A family server address is required. Open server settings to enter one."
            return nil
        }
        fetchingAppleChallenge = true
        let revision = presentationRevision
        defer { fetchingAppleChallenge = false }
        error = nil
        do {
            let nonce = try await client.appleChallenge(authenticated: linking)
            guard revision == presentationRevision, settings == linking else { return nil }
            appleNonce = nonce
            return nonce
        } catch {
            if revision == presentationRevision {
                let message = "Couldn’t start Apple sign-in. Check your home network and try again."
                if linking { appleLinkError = message } else { self.error = message }
            }
            return nil
        }
    }

    func completeAppleSignIn(
        nonce: String, result: Result<String, Error>, linking: Bool = false, setupCode: String? = nil
    ) async {
        guard appleNonce == nonce else { return }
        appleNonce = nil
        guard signedIn == linking, settings == linking else { return }
        switch result {
        case .success(let identityToken) where !identityToken.isEmpty:
            if linking {
                await updateAppleLink { try await client.linkApple(identityToken: identityToken, nonce: nonce) }
                return
            }
            await authenticate {
                try await client.loginWithApple(identityToken: identityToken, nonce: nonce, setupCode: setupCode)
            } errorMessage: { error in
                if case APIError.server(_, let detail) = error,
                   detail?.code == "APPLE_NOT_LINKED" || detail?.code == "APPLE_NOT_HOUSEHOLD" {
                    appleNeedsPassword = true
                    return Self.appleNotLinkedMessage
                }
                if error is URLError {
                    return "Couldn’t reach your family server. Check your home network and Confetti’s Local Network access in Settings, then try again."
                }
                return error.localizedDescription
            }
        case .failure(let problem) where (problem as? ASAuthorizationError)?.code == .canceled:
            break
        default:
            let message = "Apple sign-in couldn’t finish. Please try again."
            if linking { appleLinkError = message } else { self.error = message }
        }
    }

    func loadAppleLinkStatus() async {
        guard signedIn else { return }
        await updateAppleLink { try await client.appleLinkStatus() }
    }

    func unlinkApple() async {
        guard !authorizingWithApple, appleLinkStatus?.canUnlink == true else { return }
        await updateAppleLink { try await client.unlinkApple() }
    }

    func closeAppleSettings() {
        offerAppleLinkAfterPassword = false
    }

    private func updateAppleLink(_ operation: () async throws -> AppleLinkStatus) async {
        guard signedIn, !sessionChanging, !updatingAppleLink else { return }
        updatingAppleLink = true
        appleLinkError = nil
        let revision = presentationRevision
        defer { updatingAppleLink = false }
        do {
            let status = try await operation()
            guard revision == presentationRevision else { return }
            appleLinkStatus = status
        } catch {
            guard revision == presentationRevision, (error as? APIError) != .sessionChanged else { return }
            appleLinkError = error.localizedDescription
        }
    }

    private func authenticate(
        using request: () async throws -> User, errorMessage: (Error) -> String = { $0.localizedDescription }
    ) async {
        guard !sessionChanging, !authorizingWithApple else { return }
        sessionChanging = true
        let revision = presentationRevision
        busy = true; error = nil
        defer {
            if revision == presentationRevision { sessionChanging = false }
            busy = false
        }
        do {
            let user = try await request()
            let newCredential = try await client.sessionToken()
            guard revision == presentationRevision else { return }
            guard let newCredential else { throw APIError.missingSession }
            bindExtensions(to: address + "#" + String(user.id))
            clearData()
            credential = newCredential
            offlineUserID = credential?.userID
            signedIn = true
            sessionChanging = false
            await reload()
        } catch {
            if revision == presentationRevision, (error as? APIError) != .sessionChanged {
                self.error = errorMessage(error)
            }
        }
    }

    func configure(_ input: String) async {
        guard !sessionChanging else { return }
        appleNonce = nil
        sessionChanging = true
        defer { sessionChanging = false }
        busy = true; error = nil
        defer { busy = false }
        do {
            let next = try ServerAddress(input)
            _ = try await client.validateServerAddress(next)
            bindExtensions(to: nil)
            try await client.setServerAddress(next)
            try await client.logout()
            address = next.url.absoluteString
            if !fixture {
                UserDefaults.standard.set(address, forKey: "serverAddress")
                UserDefaults.standard.set(true, forKey: "serverValidated")
            }
            signedIn = false; credential = nil; settings = false
            appleNeedsPassword = false
            clearData()
        } catch { handle(error) }
    }

    func signOut() async {
        appleNonce = nil
        appleNeedsPassword = false
        presentationRevision += 1
        web = nil
        sessionChanging = true
        defer { sessionChanging = false }
        bindExtensions(to: nil)
        do { try await client.signOut() } catch { self.error = error.localizedDescription }
        signedIn = false; credential = nil; web = nil; native = nil; showIdeas = false; addIdea = false
        clearData()
    }

    private func clearData() {
        presentationRevision += 1
        web = nil
        appleLinkStatus = nil
        appleLinkError = nil
        offerAppleLinkAfterPassword = false
        sharedGiftLink = nil; reviewingGiftLink = nil
        offlineUserID = nil; currentUser = nil; pendingIdeas = []; dashboard = nil; people = []; gifts = []; occasions = []; holidays = []
        inbox = nil; budget = nil; activity = nil; christmas = false; loaded = false
        personCursor = nil; giftCursor = nil; occasionCursor = nil
    }

    func reload() async {
        guard signedIn, !reloading, !sessionChanging else { return }
        let revision = presentationRevision
        reloading = true
        busy = true; error = nil
        defer { busy = false; reloading = false }
        await importSharedIdeas()
        guard revision == presentationRevision, signedIn, !sessionChanging else { return }
        do {
            let refreshed = try await client.usableSession()
            guard revision == presentationRevision, !sessionChanging else { return }
            credential = refreshed
            let user = try await client.me()
            guard revision == presentationRevision, !sessionChanging else { return }
            if let previous = account, previous != address + "#" + String(user.id) {
                clearData()
            }
            currentUser = user
            offlineUserID = user.id
            bindExtensions(to: account)
            let loadedRevision = presentationRevision
            let refreshAccount = account
            if !fixture, let key = accountCacheKey { UserDefaults.standard.set(offlineUserID, forKey: key) }
            await flushIdeas()
            guard loadedRevision == presentationRevision, account == refreshAccount, !sessionChanging else { return }
            // A small family dataset: serial fetches keep server and memory load bounded.
            dashboard = try await client.dashboard()
            let theme = try await secondary { try await client.activeTheme() }
            christmas = theme?.themeKey == "christmas"
            let personPage = try await client.persons()
            people = personPage.items; personCursor = personPage.nextCursor
            let giftPage = try await client.gifts()
            gifts = giftPage.items; giftCursor = giftPage.nextCursor
            let occasionPage = try await client.occasions()
            guard loadedRevision == presentationRevision, account == refreshAccount, !sessionChanging else { return }
            occasions = occasionPage.items; occasionCursor = occasionPage.nextCursor
            if let refreshAccount { publishCountdown(for: refreshAccount) }
            inbox = try await secondary { try await client.ideas() }
            holidays = try await secondary { try await client.holidays() } ?? []
            activity = try await secondary { try await client.activity() }
            if let id = dashboard?.primaryOccasion?.id {
                budget = try await secondary { try await client.budget(occasionId: id) }
            }
            else { budget = nil }
            loaded = true
            loadSharedGiftLink()
        } catch { handle(error) }
    }

    private func secondary<T>(_ fetch: () async throws -> T) async throws -> T? {
        do { return try await fetch() }
        catch let error as APIError where error.isUnauthorized || error == .sessionChanged || error == .expiredSession {
            throw error
        } catch is CancellationError {
            throw CancellationError()
        } catch { return nil }
    }

    var hasMore: Bool {
        switch selection { case 1: personCursor != nil; case 2: giftCursor != nil; case 3: occasionCursor != nil; default: false }
    }
    func loadMore() async {
        busy = true
        defer { busy = false }
        do {
            switch selection {
            case 1:
                guard let cursor = personCursor else { return }
                let page = try await client.persons(cursor: cursor)
                people += page.items; personCursor = page.nextCursor
            case 2:
                guard let cursor = giftCursor else { return }
                let page = try await client.gifts(cursor: cursor)
                gifts += page.items; giftCursor = page.nextCursor
            case 3:
                guard let cursor = occasionCursor else { return }
                let page = try await client.occasions(cursor: cursor)
                occasions += page.items; occasionCursor = page.nextCursor
            default: break
            }
        } catch { handle(error) }
    }

    func open(_ path: String, title: String) {
        if path == "/ideas" { showIdeas = true }
        else if path.hasPrefix("/people/") || path.hasPrefix("/gifts/") || path.hasPrefix("/occasions/") {
            native = WebDestination(path: path, title: title)
        } else {
            webRecoveryUsed = false
            web = WebDestination(path: path, title: title)
        }
    }

    func recoverWebSession(
        _ issue: WebSessionIssue, destination: WebDestination, origin: ServerAddress,
        presented: SessionCredential
    ) async -> WebRecoveryResult {
        let revision = presentationRevision
        func isCurrent() -> Bool {
            !Task.isCancelled && signedIn && !sessionChanging && web?.id == destination.id &&
                revision == presentationRevision && address == origin.url.absoluteString
        }
        guard isCurrent() else { return .blocked }
        if issue == .logout {
            await signOut()
            return .blocked
        }
        guard !webRecoveryUsed else { return .blocked }
        webRecoveryUsed = true

        do {
            let recovered = try await client.recoverWebSession(presented, at: origin, rejected: issue == .unauthorized)
            guard isCurrent(), let recovered else { return .blocked }
            credential = recovered
            return .recovered(recovered)
        } catch {
            guard isCurrent() else { return .blocked }
            if let apiError = error as? APIError {
                if apiError.isUnauthorized || apiError == .expiredSession {
                    handle(apiError)
                    return .blocked
                }
                if case .server(let status, _) = apiError, status == 429 || status >= 500 {
                    webRecoveryUsed = false
                    return .retry
                }
            }
            if error is URLError {
                webRecoveryUsed = false
                return .retry
            }
            return .blocked
        }
    }
    private func ideaJournal() -> IdeaQueue {
        if let queue { return queue }
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let journal = IdeaQueue(file: journalFile ?? base.appendingPathComponent(fixture ? "fixture-ideas-\(UUID()).json" : "pending-ideas.json"))
        queue = journal
        return journal
    }

    func flushIdeas(retrying retryID: UUID? = nil) async {
        guard signedIn, !sessionChanging, let account else { return }
        if retryID != nil { error = nil }
        let journal = ideaJournal()
        let client = client
        do {
            if let extensions { try await journal.importSharedIdeas(from: extensions, account: account) }
            let session = try await client.captureSession()
            let items = try await journal.items(account: account)
            guard self.account == account, signedIn, !sessionChanging else { return }
            pendingIdeas = items
            try await journal.flush(account: account, retrying: retryID,
                                    find: { try await client.containsCapture($0, session: session) },
                                    send: { try await client.sendCapture($0, session: session) })
        } catch {
            if retryID != nil, self.account == account { handle(error) }
        }
        let remaining = try? await journal.items(account: account)
        if self.account == account, signedIn, !sessionChanging { pendingIdeas = remaining ?? pendingIdeas }
    }

    func importSharedIdeas() async {
        guard !sessionChanging, let extensions, let account else { return }
        let journal = ideaJournal()
        do {
            try await journal.importSharedIdeas(from: extensions, account: account)
            let items = try await journal.items(account: account)
            if self.account == account, signedIn, !sessionChanging { pendingIdeas = items }
        } catch { Self.logger.error("Shared idea import failed.") }
    }

    private func loadSharedGiftLink() {
        guard signedIn, !sessionChanging, reviewingGiftLink == nil, let account else { return }
        do {
            sharedGiftLink = try extensions?.pendingGiftLink(for: account)
            reviewingGiftLink = sharedGiftLink?.id
        } catch {
            Self.logger.error("Couldn’t read a shared gift link.")
        }
    }

    func acknowledgeSharedGiftLink(_ id: UUID) {
        guard reviewingGiftLink == id, let account, !sessionChanging else { return }
        do { try extensions?.removeGiftLink(id: id, for: account) }
        catch { Self.logger.error("Couldn’t remove a reviewed gift link.") }
    }

    func closeSharedGiftLink() {
        guard let id = reviewingGiftLink else { return }
        acknowledgeSharedGiftLink(id)
        reviewingGiftLink = nil
        loadSharedGiftLink()
    }

    private func bindExtensions(to account: String?) {
        do {
            if try extensions?.bind(account: account) == true {
                WidgetCenter.shared.reloadTimelines(ofKind: ExtensionStore.widgetKind)
            }
        } catch { Self.logger.error("Couldn’t update the extension account binding.") }
    }

    private func publishCountdown(for account: String) {
        guard let today = CalendarDate(localDate: .now) else { return }
        let primary = dashboard?.primaryOccasion.flatMap { occasion in
            occasion.date >= today ? (occasion.name, occasion.date) : nil
        }
        let upcoming = occasions.filter(\.isActive).compactMap { occasion -> (String, CalendarDate)? in
            let date = occasion.nextOccurrence ?? occasion.date
            return date >= today ? (occasion.name, date) : nil
        }.min { $0.1 < $1.1 }
        let snapshot = (primary ?? upcoming).map {
            CountdownSnapshot(title: $0.0, day: $0.1.rawValue, accessValidUntil: credential?.expiresAt)
        }
        updateCountdown(snapshot, for: account)
    }

    private func updateCountdown(_ snapshot: CountdownSnapshot?, for account: String) {
        do {
            if try extensions?.publish(snapshot, for: account) == true {
                WidgetCenter.shared.reloadTimelines(ofKind: ExtensionStore.widgetKind)
            }
        } catch { Self.logger.error("Couldn’t update the countdown cache.") }
    }

    func discardIdea(_ id: UUID) async {
        guard let account, !sessionChanging else { return }
        let journal = ideaJournal()
        do {
            try await journal.discard(id, account: account)
            let remaining = try await journal.items(account: account)
            if self.account == account { pendingIdeas = remaining }
        } catch { if self.account == account { handle(error) } }
    }
    func saveIdea(name: String, url: String, notes: String, personIds: [Int], price: Decimal? = nil) async -> Bool {
        busy = true; error = nil
        defer { busy = false }
        guard !sessionChanging, let account else { error = "Sign in once while connected before saving offline."; return false }
        do {
            let queue = ideaJournal()
            try await queue.enqueue(PendingIdea(account: account, name: name.trimmingCharacters(in: .whitespacesAndNewlines), url: url.isEmpty ? nil : url, notes: notes.isEmpty ? nil : notes, price: price, personIds: personIds))
            let items = try await queue.items(account: account)
            guard self.account == account, !sessionChanging else { return true }
            if signedIn { pendingIdeas = items }
            await flushIdeas()
            await reload()
            if signedIn, self.account == account, !sessionChanging { selection = 2; captureSaved = true }
            return true
        } catch { self.error = "Could not save on this device. " + error.localizedDescription; return false }
    }
}

struct WebDestination: Identifiable {
    let id = UUID()
    let path: String
    let title: String
}

func money(_ value: Decimal) -> String { value.formatted(.currency(code: "USD")) }
