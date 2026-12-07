import JavaScriptCore
import XCTest
@testable import FamilyGifting

@MainActor
final class SessionWebViewTests: XCTestCase {
    func testCancellationBeforePresentationSettlesContinuationWithoutOpeningSheet() async {
        let request = makeRequest()
        request.finish(nil)

        let text = await request.present { XCTFail("Cancelled request opened a sheet") }

        XCTAssertNil(text)
        XCTAssertFalse(request.isPresenting)
    }

    func testCancellationClosesPresentationAndDiscardsLateTranscript() async {
        let request = makeRequest()
        let text = await request.present {
            XCTAssertTrue(request.isPresenting)
            request.finish(nil)
            request.finish("Stale transcript")
        }

        XCTAssertNil(text)
        XCTAssertFalse(request.isPresenting)
    }

    func testNativeDeadlineClosesPendingPresentationWithoutWebEvents() async {
        let request = makeRequest()
        let text = await request.present {
            XCTAssertTrue(request.isPresenting)
            request.cancelAtExpiry(Date()) { request.finish(nil) }
        }

        XCTAssertNil(text)
        XCTAssertFalse(request.isPresenting)
    }

    func testSoftNavigationAndBackCancelOnlyTheirOwnRequests() throws {
        let js = try bridgeContext()
        js.evaluateScript("""
            confettiDictation.compose('first');
            history.pushState({}, '', '/chat?occurrence=2');
            confettiDictation.compose('second');
            confettiDictation.cancel('first');
            """)
        XCTAssertTrue(js.evaluateScript("confettiDictation.ownsRequest('second')").toBool())
        XCTAssertEqual(js.evaluateScript("cancelled.join(',')").toString(), "first")

        // Back can traverse a same-URL entry. It must invalidate even without a pathname change.
        js.evaluateScript("listeners.popstate()")
        XCTAssertFalse(js.evaluateScript("confettiDictation.ownsRequest('second')").toBool())
        XCTAssertEqual(js.evaluateScript("cancelled.join(',')").toString(), "first,second")
        XCTAssertNil(js.exception)
    }

    func testCredentialExpiryAndAccountReplacementCancelWithoutReact() throws {
        let js = try bridgeContext()
        js.evaluateScript("""
            confettiDictation.compose('expired');
            Date.now = () => Number(localStorage.getItem('auth_token_expiry'));
            tick();
            """)
        XCTAssertFalse(js.evaluateScript("confettiDictation.ownsRequest('expired')").toBool())
        XCTAssertEqual(js.evaluateScript("cancelled.join(',')").toString(), "expired")

        js.evaluateScript("""
            Date.now = () => 0;
            confettiDictation.compose('old-account');
            localStorage.setItem('auth_token', 'different-account');
            tick();
            confettiDictation.compose('new-account');
            """)
        XCTAssertEqual(js.evaluateScript("cancelled.join(',')").toString(), "expired,old-account")
        XCTAssertEqual(js.evaluateScript("opened.join(',')").toString(), "expired,old-account")
        XCTAssertNil(js.exception)
    }

    private func makeRequest() -> DictationRequest {
        DictationRequest(id: UUID(), url: URL(string: "https://example.test/chat")!)
    }

    private func bridgeContext() throws -> JSContext {
        let context = try XCTUnwrap(JSContext())
        context.evaluateScript("""
            const window = globalThis;
            window.top = window;
            const origin = 'https://example.test';
            const location = { origin, href: origin + '/chat', pathname: '/chat' };
            const document = { get baseURI() { return location.href; } };
            class URL {
                constructor(value) {
                    this.origin = origin;
                    this.pathname = value.replace(origin, '').split('?')[0];
                }
            }
            const storage = () => {
                const entries = new Map();
                return {
                    setItem(key, value) { entries.set(key, value); },
                    removeItem(key) { entries.delete(key); },
                    getItem(key) { return entries.get(key) ?? null; },
                };
            };
            const localStorage = storage();
            const sessionStorage = storage();
            const listeners = {};
            window.addEventListener = (event, listener) => { listeners[event] = listener; };
            let tick;
            const setInterval = callback => { tick = callback; return 1; };
            const clearInterval = () => {};
            const history = {
                pushState(state, title, url) { location.href = origin + url; },
                replaceState(state, title, url) { this.pushState(state, title, url); },
            };
            window.fetch = () => Promise.resolve({});
            class XMLHttpRequest { open() {} }
            const opened = [];
            const cancelled = [];
            window.webkit = { messageHandlers: {
                confettiCompose: {
                    postMessage({ action, id }) {
                        if (action === 'cancel') {
                            cancelled.push(id);
                            return Promise.resolve(null);
                        }
                        opened.push(id);
                        return new Promise(() => {});
                    },
                },
            } };
            """)
        let script = try XCTUnwrap(WebSessionScript.source(
            origin: URL(string: "https://example.test")!,
            token: "synthetic-token",
            expiresAt: Date(timeIntervalSince1970: 4_102_444_800)
        ))
        context.evaluateScript(script)
        XCTAssertNil(context.exception)
        return context
    }
}
