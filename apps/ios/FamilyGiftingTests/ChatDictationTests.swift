import SwiftUI
import UIKit
import XCTest
@testable import FamilyGifting

@MainActor
final class ChatDictationTests: XCTestCase {
    func testStopKeepsPartialAndTranscriptCanOnlyBeTakenOnce() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        await dictation.record(locale: .current)

        speech.callbacks[0](.init(text: " Paper stars "))
        XCTAssertEqual(dictation.transcript, "Paper stars")
        XCTAssertNil(dictation.takeTranscript())

        dictation.stop()
        XCTAssertEqual(dictation.phase, .finishing)
        XCTAssertEqual(speech.finishCount, 1)
        speech.callbacks[0](.init(text: "", isFinal: true))
        speech.callbacks[0](.init(text: "Duplicate final", isFinal: true))

        XCTAssertEqual(dictation.takeTranscript(), "Paper stars")
        XCTAssertNil(dictation.takeTranscript())
        XCTAssertTrue(dictation.transcript.isEmpty)
    }

    func testInterruptionDiscardsPartialAndOldCallbacksCannotAffectRetry() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        await dictation.record(locale: .current)
        speech.callbacks[0](.init(text: "Old draft"))
        dictation.stop()
        dictation.discard(message: "Interrupted")

        XCTAssertTrue(dictation.transcript.isEmpty)
        XCTAssertEqual(speech.cancelCount, 1)
        await dictation.record(locale: .current)
        speech.callbacks[0](.init(text: "Old final", isFinal: true))
        XCTAssertEqual(dictation.phase, .recording)
        XCTAssertTrue(dictation.transcript.isEmpty)

        speech.callbacks[1](.init(text: "Fresh draft", isFinal: true))
        XCTAssertEqual(dictation.takeTranscript(), "Fresh draft")
    }

    // With an isolated deinit on the Apple capture, closing the real sheet crashed the app.
    func testClosingTheRealSheetReleasesAppleCaptureSafely() async throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        var window: UIWindow? = UIWindow(windowScene: scene)
        let host = UIViewController()
        window?.rootViewController = host
        window?.makeKeyAndVisible()
        host.present(UIHostingController(rootView: ChatDictationSheet { _ in }), animated: false)
        try await Task.sleep(for: .milliseconds(500))
        XCTAssertNotNil(host.presentedViewController)
        host.dismiss(animated: false)
        try await Task.sleep(for: .milliseconds(500))
        XCTAssertNil(host.presentedViewController)
        window?.isHidden = true
        window = nil
    }

    func testDismissalWhilePermissionIsPendingPreventsCapture() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        speech.onMicrophonePermission = { [weak dictation] in dictation?.close() }

        await dictation.record(locale: .current)

        XCTAssertTrue(speech.callbacks.isEmpty)
        XCTAssertEqual(dictation.phase, .closed)
        XCTAssertNil(dictation.takeTranscript())
    }

    func testAudioConfigurationChangeDiscardsRecordingAndOffersRetry() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        await dictation.record(locale: .current)

        speech.callbacks[0](.init(text: "Stale partial"))
        speech.callbacks[0](.init(text: "Stale final", isFinal: true, audioConfigurationChanged: true))

        XCTAssertEqual(speech.cancelCount, 1)
        XCTAssertEqual(speech.finishCount, 0)
        XCTAssertEqual(dictation.phase, .idle)
        XCTAssertTrue(dictation.transcript.isEmpty)
        XCTAssertTrue(dictation.canRecord)
        XCTAssertFalse(dictation.canInsert)
        XCTAssertEqual(dictation.status, "Audio input changed. Tap Record to start again.")
    }

    func testQueuedAudioConfigurationChangeInvalidatesFinishingButCannotCancelRetry() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        await dictation.record(locale: .current)
        speech.callbacks[0](.init(text: "Stale partial"))
        dictation.stop()

        speech.callbacks[0](.init(audioConfigurationChanged: true))
        speech.callbacks[0](.init(text: "Late final", isFinal: true))
        XCTAssertEqual(dictation.phase, .idle)
        XCTAssertNil(dictation.takeTranscript())

        await dictation.record(locale: .current)
        speech.callbacks[1](.init(text: "Fresh draft"))
        speech.callbacks[0](.init(audioConfigurationChanged: true))
        XCTAssertEqual(speech.cancelCount, 1)
        XCTAssertEqual(dictation.phase, .recording)
        XCTAssertEqual(dictation.transcript, "Fresh draft")
        speech.callbacks[1](.init(text: "Fresh draft", isFinal: true))
        XCTAssertEqual(dictation.takeTranscript(), "Fresh draft")
    }

    func testSilenceOffersRetryAndRecognitionFailureKeepsUsefulText() async {
        let speech = TestChatSpeechCapture()
        let dictation = ChatDictation(speech: speech)
        await dictation.record(locale: .current)
        dictation.stop()
        speech.callbacks[0](.init(text: " \n", isFinal: true))
        XCTAssertTrue(dictation.canRecord)
        XCTAssertFalse(dictation.canInsert)

        await dictation.record(locale: .current)
        speech.callbacks[1](.init(text: "Gift ribbon"))
        speech.callbacks[1](.init(failed: true))
        XCTAssertEqual(dictation.takeTranscript(), "Gift ribbon")
    }
}

@MainActor
private final class TestChatSpeechCapture: ChatSpeechCapture {
    var callbacks: [@MainActor @Sendable (ChatSpeechResult) -> Void] = []
    var finishCount = 0
    var cancelCount = 0
    var onMicrophonePermission: (() -> Void)?

    func requestSpeechPermission() async -> Bool { true }

    func requestMicrophonePermission() async -> Bool {
        onMicrophonePermission?()
        return true
    }

    func start(
        locale: Locale,
        onResult: @escaping @MainActor @Sendable (ChatSpeechResult) -> Void
    ) throws(ChatSpeechStartError) {
        callbacks.append(onResult)
    }

    func finish() { finishCount += 1 }
    func cancel() { cancelCount += 1 }
}
