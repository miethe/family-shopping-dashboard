import XCTest
import UIKit
import AuthenticationServices
import FamilyGiftingKit
import GiftingExtensions
@testable import FamilyGifting

@MainActor
final class AppModelTests: XCTestCase {
    func testSampleLoadsAndSignOutClearsData() async {
        let model = AppModel(arguments: ["app", "--fixture", "sample"])
        await model.start()
        XCTAssertTrue(model.signedIn)
        XCTAssertTrue(model.loaded)
        XCTAssertNotNil(model.dashboard)
        await model.signOut()
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.dashboard)
        XCTAssertTrue(model.people.isEmpty)
    }

    func testDefaultWebExpiryReturnsToNativeSignIn() async throws {
        try await assertDefaultWebSignIn(after: .expired)
    }

    func testDefaultWeb401ReturnsToNativeSignInAfterBearerIsRejected() async throws {
        try await assertDefaultWebSignIn(after: .unauthorized)
    }

    func testDefaultWebRecoveryAdoptsLaterCredentialOnce() async throws {
        let store = MemoryTokenStore()
        let transport = AccessOnlyWebTransport()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store)
        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client)
        _ = try await client.login(email: "member@example.invalid", password: "fixture-password")
        await model.start()
        let original = try XCTUnwrap(model.credential)
        model.open("/dashboard", title: "Web Planner")
        let destination = try XCTUnwrap(model.web)

        let successor = try await client.refreshSession()
        let result = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: original)
        XCTAssertEqual(result, .recovered(successor))
        XCTAssertEqual(model.web?.id, destination.id)
        XCTAssertEqual(model.credential, successor)
        let repeated = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: original)
        XCTAssertEqual(repeated, .blocked)

        await transport.setAccountStatus(401)
        let rejected = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: successor)
        XCTAssertEqual(rejected, .blocked)
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.web)
        let paths = await transport.authPaths
        XCTAssertEqual(paths, ["/api/v1/auth/login", "/api/v1/auth/me", "/api/v1/auth/refresh", "/api/v1/auth/me"])
    }

    private func assertDefaultWebSignIn(after issue: WebSessionIssue) async throws {
        let journal = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: journal) }
        let transport = AccessOnlyWebTransport()
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store)
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client, journalFile: journal)
        await model.start()
        await model.authenticate(email: "member@example.invalid", password: "fixture-password", register: false)
        XCTAssertTrue(model.signedIn)
        let original = try XCTUnwrap(model.credential)
        let draft = await model.saveIdea(name: "Paper kite", url: "", notes: "", personIds: [])
        XCTAssertTrue(draft)
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Paper kite"])
        model.open("/chat", title: "Chat")
        let destination = try XCTUnwrap(model.web)
        let pathCount = await transport.authPaths.count

        if issue == .expired {
            var fields = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(original)) as? [String: Any])
            fields["expiresAt"] = Date.distantPast.timeIntervalSinceReferenceDate
            store.write(try JSONDecoder().decode(SessionCredential.self, from: JSONSerialization.data(withJSONObject: fields)))
        } else {
            let unrelated = await model.recoverWebSession(issue, destination: destination, origin: .fixture, presented: original)
            XCTAssertEqual(unrelated, .recovered(original), "a valid session should reload, not dead-end")
            XCTAssertTrue(model.signedIn)
            let repeated = await model.recoverWebSession(issue, destination: destination, origin: .fixture, presented: original)
            XCTAssertEqual(repeated, .blocked, "a page that keeps failing must not reload forever")
            XCTAssertTrue(model.signedIn)
            XCTAssertEqual(store.read(), original)
            await transport.setAccountStatus(503)
            let transient = await model.recoverWebSession(issue, destination: destination, origin: .fixture, presented: original)
            XCTAssertEqual(transient, .retry)
            XCTAssertEqual(store.read(), original)
            await transport.setAccountStatus(401)
        }

        let result = await model.recoverWebSession(issue, destination: destination, origin: .fixture, presented: original)
        XCTAssertEqual(result, .blocked)
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.web)
        XCTAssertNil(model.credential)
        XCTAssertEqual(model.error, APIError.expiredSession.localizedDescription)
        XCTAssertTrue(model.canCaptureOffline)
        let active = try await client.sessionToken()
        XCTAssertNil(active)
        XCTAssertEqual(store.read()?.userID, original.userID)
        let paths = await transport.authPaths
        XCTAssertEqual(Array(paths.dropFirst(pathCount)),
                       issue == .expired ? [] : Array(repeating: "/api/v1/auth/me", count: 4))
        await model.resume() // Same callback as sheet dismissal.
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.web)

        await transport.setAccountStatus(200)
        await model.authenticate(email: "member@example.invalid", password: "fixture-password", register: false)
        XCTAssertTrue(model.signedIn)
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Paper kite"])
    }

    func testWebRecoveryKeepsDestinationAndStopsAfterOneReplacement() async throws {
        let transport = WebRecoveryTransport()
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store, nativeSessionsFor: .fixture)
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client)
        await model.authenticate(email: "member@example.invalid", password: "fixture-password", register: false)
        let original = try XCTUnwrap(model.credential)
        model.open("/chat", title: "Chat")
        let destination = try XCTUnwrap(model.web)

        let offline = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: original)
        XCTAssertEqual(offline, .retry)
        XCTAssertEqual(store.read(), original)
        let result = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: original)
        let refreshed = try XCTUnwrap(model.credential)
        XCTAssertEqual(result, .recovered(refreshed))
        XCTAssertEqual(refreshed.accessToken, "successor")
        XCTAssertEqual(model.web?.id, destination.id)
        XCTAssertEqual(model.web?.path, "/chat")

        let repeated = await model.recoverWebSession(.unauthorized, destination: destination, origin: .fixture, presented: refreshed)
        XCTAssertEqual(repeated, .blocked)
        XCTAssertTrue(model.signedIn)
        let paths = await transport.sessionPaths
        XCTAssertEqual(paths, ["/api/v1/auth/session/refresh", "/api/v1/auth/session/refresh"])

        _ = await model.recoverWebSession(.logout, destination: destination, origin: .fixture, presented: refreshed)
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.web)
        XCTAssertNil(store.read())
        let afterLogout = await transport.sessionPaths
        XCTAssertEqual(afterLogout.last, "/api/v1/auth/session/revoke")
    }

    func testDismissedWebPresentationCannotRecoverAfterChatReopens() async throws {
        let model = AppModel(arguments: ["app", "--fixture", "sample"])
        await model.start()
        let credential = try XCTUnwrap(model.credential)
        model.open("/chat", title: "Chat")
        let old = try XCTUnwrap(model.web)
        model.web = nil
        model.open("/chat", title: "Chat")

        let result = await model.recoverWebSession(.logout, destination: old, origin: .fixture, presented: credential)
        XCTAssertEqual(result, .blocked)
        XCTAssertNotEqual(model.web?.id, old.id)
        XCTAssertTrue(model.signedIn)
    }

    func testEmptyAndChristmasFixtures() async {
        let empty = AppModel(arguments: ["app", "--fixture", "empty"])
        await empty.start()
        XCTAssertTrue(empty.loaded)
        XCTAssertTrue(empty.people.isEmpty)
        let christmas = AppModel(arguments: ["app", "--fixture", "christmas"])
        await christmas.start()
        XCTAssertTrue(christmas.christmas)
    }

    func testBundledFontsAreRegistered() {
        XCTAssertNotNil(UIFont(name: "Montserrat-Bold", size: 16))
        XCTAssertNotNil(UIFont(name: "OpenSans", size: 16))
    }

    func testSignInFixtureStartsSignedOut() async {
        let model = AppModel(arguments: ["app", "--fixture", "signin"])
        await model.start()
        XCTAssertEqual(model.address, ServerAddress.fixture.url.absoluteString)
        XCTAssertFalse(model.signedIn)
    }

    func testBuildOriginIsAvailableWithoutAStoredServerOverride() throws {
        let origin = try XCTUnwrap(Bundle.main.object(forInfoDictionaryKey: "ConfettiServerURL") as? String)
        let configuredOrigin = try ServerAddress(origin)
        XCTAssertEqual(AppModel.initialServerAddress(override: nil, buildDefault: origin), configuredOrigin)
        XCTAssertEqual(AppModel.initialServerAddress(override: "https://preview.example.invalid/", buildDefault: origin)?.url.absoluteString,
                       "https://preview.example.invalid")
        XCTAssertEqual(AppModel.initialServerAddress(override: "https://preview.example.invalid/path", buildDefault: origin),
                       configuredOrigin)
    }

    func testAppleCancellationIsNeutralAndAnAttemptCanOnlyCompleteOnce() async throws {
        let transport = AppleTestTransport()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: MemoryTokenStore())
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client)
        await model.start()
        let challenge = await model.beginAppleSignIn()
        let nonce = try XCTUnwrap(challenge)
        XCTAssertFalse(nonce.isEmpty)
        XCTAssertTrue(model.authorizingWithApple)
        let overlapping = await model.beginAppleSignIn()
        XCTAssertNil(overlapping)
        await model.completeAppleSignIn(nonce: nonce, result: .failure(ASAuthorizationError(.canceled)))
        await model.completeAppleSignIn(nonce: nonce, result: .success("stale-token"))

        XCTAssertFalse(model.authorizingWithApple)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.signedIn)
        XCTAssertNil(model.error)
        let exchanges = await transport.exchanges
        XCTAssertEqual(exchanges, 0)
        let next = await model.beginAppleSignIn()
        XCTAssertNotEqual(next, nonce)
    }

    func testAppleSignInUsesTheNormalSessionAndSignOutPath() async throws {
        let transport = AppleTestTransport()
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store)
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client)
        await model.start()
        let challenge = await model.beginAppleSignIn()
        let nonce = try XCTUnwrap(challenge)
        await model.completeAppleSignIn(nonce: nonce, result: .success("fixture-apple-token"))

        XCTAssertTrue(model.signedIn)
        XCTAssertTrue(model.loaded)
        XCTAssertFalse(model.busy)
        XCTAssertEqual(model.currentUser?.id, store.read()?.userID)
        XCTAssertEqual(model.credential?.accessToken, FixtureTransport.token)
        await model.signOut()
        XCTAssertNil(store.read())
        XCTAssertNil(model.currentUser)
        XCTAssertFalse(model.signedIn)
    }

    func testUnlinkedApplePromptsForPasswordAndLinksWithFreshCredential() async throws {
        // Relay and shared-email mismatches receive the same server code.
        let transport = AppleTestTransport(notLinked: true)
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store)
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client)
        await model.start()
        let challenge = await model.beginAppleSignIn()
        let nonce = try XCTUnwrap(challenge)
        await model.completeAppleSignIn(nonce: nonce, result: .success("fixture-apple-token"))

        XCTAssertFalse(model.signedIn)
        XCTAssertFalse(model.busy)
        XCTAssertFalse(model.authorizingWithApple)
        XCTAssertNil(model.currentUser)
        XCTAssertNil(store.read())
        XCTAssertEqual(AppModel.appleEmailSharingPrompt, "At the Apple prompt, choose Share My Email.")
        XCTAssertEqual(
            model.error,
            "This Apple ID isn't linked to a Confetti account yet. Sign in with your email and password to link it. "
                + "A hidden (relay) email can't be matched yet. Choose Share My Email at the Apple prompt or link from Settings after signing in."
        )
        XCTAssertTrue(model.appleNeedsPassword)

        await model.authenticate(email: "member@example.invalid", password: "fixture-password", register: false)
        XCTAssertTrue(model.signedIn)
        XCTAssertTrue(model.settings)
        XCTAssertTrue(model.offerAppleLinkAfterPassword)
        await model.loadAppleLinkStatus()
        XCTAssertEqual(model.appleLinkStatus?.linked, false)
        let newChallenge = await model.beginAppleSignIn(linking: true)
        let freshNonce = try XCTUnwrap(newChallenge)
        XCTAssertNotEqual(nonce, freshNonce)
        await model.completeAppleSignIn(nonce: freshNonce, result: .success("fresh-token"), linking: true)
        XCTAssertEqual(model.appleLinkStatus?.linked, true)
        XCTAssertEqual(model.appleLinkStatus?.canUnlink, true)
        XCTAssertEqual(store.read()?.accessToken, FixtureTransport.token)

        await model.unlinkApple()
        XCTAssertEqual(model.appleLinkStatus?.linked, false)
    }

    func testAppleNetworkErrorLeavesSignInAvailableForRetry() async throws {
        let transport = AppleTestTransport(offline: true)
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: store)
        let model = AppModel(arguments: ["app", "--fixture", "signin"], fixtureClient: client)
        await model.start()
        let challenge = await model.beginAppleSignIn()
        let nonce = try XCTUnwrap(challenge)
        await model.completeAppleSignIn(nonce: nonce, result: .success("fixture-apple-token"))

        XCTAssertFalse(model.signedIn)
        XCTAssertFalse(model.busy)
        XCTAssertNil(store.read())
        XCTAssertTrue(model.error?.contains("Local Network") == true)
        let retry = await model.beginAppleSignIn()
        XCTAssertNotNil(retry)
        XCTAssertNil(model.error)
    }

    func testOfflineCaptureStaysVisible() async {
        let model = AppModel(arguments: ["app", "--fixture", "sample", "--offline"])
        await model.start()
        let saved = await model.saveIdea(name: "Hartwell art set", url: "", notes: "", personIds: [])
        XCTAssertTrue(saved)
        XCTAssertEqual(model.pendingIdeas.count, 1)
        XCTAssertFalse(model.pendingIdeas[0].attempted)
        await model.flushIdeas()
        XCTAssertEqual(model.pendingIdeas.count, 1)
    }

    func testOnlineCaptureAppearsInCatalogInbox() async {
        let model = AppModel(arguments: ["app", "--fixture", "sample"])
        await model.start()
        let saved = await model.saveIdea(name: "Hartwell kite", url: "", notes: "", personIds: [])
        XCTAssertTrue(saved)
        XCTAssertTrue(model.pendingIdeas.isEmpty)
        XCTAssertTrue(model.gifts.contains { $0.name == "Hartwell kite" })
    }

    func testNativeHomeDestinations() {
        let model = AppModel(arguments: ["app", "--fixture", "sample"])
        model.open("/people/3/profile", title: "Juno")
        XCTAssertEqual(model.native?.path, "/people/3/profile")
        XCTAssertNil(model.web)
        model.open("/ideas", title: "Ideas")
        XCTAssertTrue(model.showIdeas)
        model.open("/budgets", title: "Budget")
        XCTAssertEqual(model.web?.path, "/budgets")
    }

    func testChatAndPlannerUseSignedInWebPresentation() async {
        let model = AppModel(arguments: ["app", "--fixture", "sample"])
        await model.start()
        XCTAssertTrue(model.signedIn)
        XCTAssertNotNil(model.credential)

        for (path, title, selectedTab) in [("/chat", "Chat", 0), ("/dashboard", "Web Planner", 4)] {
            model.selection = selectedTab
            model.open(path, title: title)
            XCTAssertEqual(model.web?.path, path)
            XCTAssertEqual(model.web?.title, title)
            XCTAssertNil(model.native)
            XCTAssertFalse(model.showIdeas)
            XCTAssertEqual(model.selection, selectedTab)
            model.web = nil
        }
    }

    func testSignOutHidesPendingAndNativeSheets() async {
        let model = AppModel(arguments: ["app", "--fixture", "sample", "--offline"])
        await model.start()
        _ = await model.saveIdea(name: "Hartwell book", url: "", notes: "", personIds: [])
        model.open("/people/new", title: "Add")
        await model.signOut()
        XCTAssertTrue(model.pendingIdeas.isEmpty)
        XCTAssertNil(model.native)
        XCTAssertFalse(model.showIdeas)
    }

    func testExtensionCaptureImportsIntoOfflineQueueAndSignOutClearsCountdown() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = ExtensionStore(directory: root.appendingPathComponent("shared"))
        let transport = ExtensionTestTransport()
        let client = try await extensionFixture(transport: transport)
        let model = AppModel(arguments: ["app", "--fixture", "sample", "--offline"], fixtureClient: client,
                             extensionStore: store, journalFile: root.appendingPathComponent("journal.json"))
        await model.start()
        let binding = try XCTUnwrap(store.binding())
        XCTAssertNotNil(try store.countdown())
        try store.save(SharedIdeaDraft(name: "Hartwell paper kite", url: "https://example.invalid/kite", notes: nil),
                       using: binding)
        await transport.setOffline(true)
        await model.resume()
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Hartwell paper kite"])
        await transport.setOffline(false)
        await model.signOut()
        XCTAssertNil(try store.binding())
        XCTAssertNil(try store.countdown())
        XCTAssertTrue(model.pendingIdeas.isEmpty)
        await model.authenticate(email: "sam@hartwell.example", password: "fixture-password", register: false)
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Hartwell paper kite"])
    }

    func testSharedGiftLinkOpensForReviewWithoutImportingAGift() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = ExtensionStore(directory: root.appendingPathComponent("shared"))
        let client = try await extensionFixture(transport: FixtureTransport(scenario: .sample))
        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client,
                             extensionStore: store, journalFile: root.appendingPathComponent("journal.json"))
        await model.start()
        let before = model.gifts.map(\.id)
        let binding = try XCTUnwrap(store.binding())
        let url = "https://cloud-cart.example/blocks"
        try store.saveGiftLink(url: url, notes: "", product: SharedProduct(safariFields: ["title": "Rainbow blocks"]),
                               using: binding)
        await model.resume()
        XCTAssertEqual(model.sharedGiftLink?.url, url)
        XCTAssertEqual(model.sharedGiftLink?.product?.title, "Rainbow blocks")
        XCTAssertEqual(model.gifts.map(\.id), before)
        XCTAssertTrue(model.pendingIdeas.isEmpty)
        model.sharedGiftLink = nil
        model.closeSharedGiftLink()
        await model.resume()
        XCTAssertNil(model.sharedGiftLink)
    }

    func testChangingServerInvalidatesExtensionBindingAndCountdown() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = ExtensionStore(directory: root)
        let client = try await extensionFixture(transport: FixtureTransport(scenario: .sample))
        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client,
                             extensionStore: store, journalFile: root.appendingPathComponent("journal.json"))
        await model.start()
        XCTAssertNotNil(try store.countdown())
        await model.configure("https://other.example.invalid")
        XCTAssertNil(try store.countdown())
        XCTAssertNil(try store.binding())
    }

    func testExpiredLoginClearsCountdownAndKeepsOfflineShareBinding() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = ExtensionStore(directory: root.appendingPathComponent("shared"))
        let tokens = MemoryTokenStore(token: FixtureTransport.token)
        let client = try await extensionFixture(transport: FixtureTransport(scenario: .sample), tokens: tokens)
        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client,
                             extensionStore: store, journalFile: root.appendingPathComponent("journal.json"))
        await model.start()
        let binding = try XCTUnwrap(store.binding())
        XCTAssertNotNil(try store.countdown())
        tokens.write(SessionCredential(accessToken: FixtureTransport.token, expiresAt: .distantPast))
        await model.resume()
        XCTAssertFalse(model.signedIn)
        XCTAssertTrue(model.canCaptureOffline)
        XCTAssertNil(try store.countdown())
        XCTAssertEqual(try store.binding(), binding)
        try store.save(SharedIdeaDraft(name: "Kite", url: nil, notes: nil), using: binding)
    }

    private func extensionFixture(transport: any HTTPTransport,
                                  tokens: MemoryTokenStore = MemoryTokenStore(token: FixtureTransport.token)) async throws -> APIClient {
        let client = APIClient(address: .fixture, transport: transport, tokenStore: tokens)
        let nextWeek = try XCTUnwrap(Calendar.current.date(byAdding: .day, value: 7, to: .now))
        let date = try XCTUnwrap(CalendarDate(localDate: nextWeek))
        _ = try await client.createEventOccasion(EventOccasionCreate(name: "Kite Day", type: .other, date: date))
        return client
    }

    func testOptionalFeedFailuresLeaveEverydayLoopLoaded() async {
        let client = APIClient(address: .fixture, transport: BrokenFeeds(), tokenStore: MemoryTokenStore(token: FixtureTransport.token))
        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client)
        await model.start()
        XCTAssertTrue(model.loaded)
        XCTAssertNotNil(model.dashboard)
        XCTAssertFalse(model.people.isEmpty)
        XCTAssertFalse(model.gifts.isEmpty)
        XCTAssertFalse(model.occasions.isEmpty)
        XCTAssertNil(model.inbox)
        XCTAssertTrue(model.holidays.isEmpty)
        XCTAssertNil(model.activity)
        XCTAssertNil(model.budget)
        XCTAssertNil(model.error)
    }

    func testExpiredSessionCanCaptureAndSameAccountRecoversItsJournal() async throws {
        let store = MemoryTokenStore()
        let client = APIClient(address: .fixture, transport: FixtureTransport(scenario: .sample, offlineWrites: true), tokenStore: store)
        _ = try await client.login(email: "sam@hartwell.example", password: "fixture-password")
        let before = try XCTUnwrap(store.read())
        var encoded = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(before)) as? [String: Any])
        encoded["expiresAt"] = Date.distantPast.timeIntervalSinceReferenceDate
        store.write(try JSONDecoder().decode(SessionCredential.self, from: JSONSerialization.data(withJSONObject: encoded)))

        let model = AppModel(arguments: ["app", "--fixture", "sample"], fixtureClient: client)
        await model.start()
        XCTAssertFalse(model.signedIn)
        XCTAssertTrue(model.canCaptureOffline)
        let saved = await model.saveIdea(name: "Hartwell travel game", url: "", notes: "", personIds: [])
        XCTAssertTrue(saved)
        await model.authenticate(email: "sam@hartwell.example", password: "fixture-password", register: false)
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Hartwell travel game"])
        await model.signOut()
        XCTAssertFalse(model.canCaptureOffline)
        XCTAssertTrue(model.pendingIdeas.isEmpty)
        await model.authenticate(email: "sam@hartwell.example", password: "fixture-password", register: false)
        XCTAssertEqual(model.pendingIdeas.map(\.name), ["Hartwell travel game"])
        if let id = model.pendingIdeas.first?.id {
            await model.discardIdea(id)
        }
        XCTAssertTrue(model.pendingIdeas.isEmpty)
    }

}

private actor AccessOnlyWebTransport: HTTPTransport {
    private let fixture = FixtureTransport(scenario: .sample, offlineWrites: true)
    private var accountStatus = 200
    private(set) var authPaths: [String] = []

    func setAccountStatus(_ status: Int) { accountStatus = status }

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        if let path = request.url?.path, path.hasPrefix("/api/v1/auth/") {
            authPaths.append(path)
            if path == "/api/v1/auth/me", accountStatus != 200 {
                return HTTPResponse(statusCode: accountStatus, body: Data())
            }
            if path == "/api/v1/auth/refresh" {
                let token = #"{"access_token":"successor","token_type":"bearer","expires_in":86400}"#
                return HTTPResponse(statusCode: 200, body: Data(token.utf8))
            }
        }
        return try await fixture.send(request)
    }
}

private actor WebRecoveryTransport: HTTPTransport {
    private let fixture = FixtureTransport(scenario: .sample)
    private(set) var sessionPaths: [String] = []

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        switch request.url?.path {
        case "/api/v1/auth/login":
            let response = try await fixture.send(request)
            var body = try XCTUnwrap(JSONSerialization.jsonObject(with: response.body) as? [String: Any])
            body["refresh_token"] = "fixture-refresh"
            body["refresh_expires_in"] = 3_600
            return HTTPResponse(statusCode: 200, body: try JSONSerialization.data(withJSONObject: body))
        case "/api/v1/auth/session/refresh":
            sessionPaths.append("/api/v1/auth/session/refresh")
            if sessionPaths.count == 1 { throw URLError(.notConnectedToInternet) }
            let body = #"{"access_token":"successor","token_type":"bearer","expires_in":900,"refresh_token":"successor-refresh","refresh_expires_in":3600}"#
            return HTTPResponse(statusCode: 200, body: Data(body.utf8))
        case "/api/v1/auth/session/revoke":
            sessionPaths.append("/api/v1/auth/session/revoke")
            return HTTPResponse(statusCode: 204, body: Data())
        default:
            return try await fixture.send(request)
        }
    }
}

private actor AppleTestTransport: HTTPTransport {
    private let fixture = FixtureTransport(scenario: .sample)
    private let offline: Bool
    private let notLinked: Bool
    private(set) var exchanges = 0

    init(offline: Bool = false, notLinked: Bool = false) {
        self.offline = offline
        self.notLinked = notLinked
    }

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        if request.url?.path == "/api/v1/auth/apple/challenge" {
            return HTTPResponse(statusCode: 200, body: Data("{\"nonce\":\"\(UUID().uuidString)\",\"expires_in\":300}".utf8))
        }
        guard request.url?.path == "/api/v1/auth/apple" else { return try await fixture.send(request) }
        exchanges += 1
        if offline { throw URLError(.notConnectedToInternet) }
        if notLinked {
            return HTTPResponse(statusCode: 403, body: Data(#"{"error":{"code":"APPLE_NOT_LINKED","message":"Unavailable"}}"#.utf8))
        }

        // Feed the existing fixture's login response through the Apple endpoint's identical response contract.
        var login = request
        login.url = ServerAddress.fixture.url.appending(path: "api/v1/auth/login")
        return try await fixture.send(login)
    }
}

private actor BrokenFeeds: HTTPTransport {
    private let fixture = FixtureTransport(scenario: .sample)

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        if let path = request.url?.path,
           ["/api/v1/ideas/inbox", "/api/v1/holidays", "/api/v1/activity",
            "/api/v1/budgets/occasions/1/meter"].contains(path) {
            return HTTPResponse(statusCode: 200, body: Data("null".utf8))
        }
        return try await fixture.send(request)
    }
}

private actor ExtensionTestTransport: HTTPTransport {
    private var offline = false
    private let fixture = FixtureTransport(scenario: .sample, offlineWrites: true)

    func setOffline(_ value: Bool) { offline = value }

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        if offline { throw URLError(.notConnectedToInternet) }
        return try await fixture.send(request)
    }
}
