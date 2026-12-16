import Combine
import Foundation

@MainActor
final class ChatDictation: ObservableObject {
    enum Phase {
        case idle, requestingPermission, recording, finishing, review, closed
    }

    @Published private(set) var phase: Phase = .idle
    @Published private(set) var transcript = ""
    @Published private(set) var status: LocalizedStringResource? = "Speak to draft a message on this device."

    var canRecord: Bool { phase == .idle || phase == .review }
    var canInsert: Bool { phase == .review && !transcript.isEmpty }

    private let speech: any ChatSpeechCapture
    private var attempt: UUID?
    private var finishTimeout: Task<Void, Never>?

    init(speech: any ChatSpeechCapture) {
        self.speech = speech
    }

    func record(locale: Locale) async {
        guard canRecord else { return }
        let id = UUID()
        attempt = id
        transcript = ""
        phase = .requestingPermission
        status = "Checking speech and microphone access…"

        let speechAllowed = await speech.requestSpeechPermission()
        guard attempt == id else { return }
        guard speechAllowed else {
            complete(message: "Allow Speech Recognition in Settings to dictate.")
            return
        }

        let micAllowed = await speech.requestMicrophonePermission()
        guard attempt == id else { return }
        guard micAllowed else {
            complete(message: "Allow Microphone access in Settings to dictate.")
            return
        }

        do {
            try speech.start(locale: locale) { [weak self] result in
                self?.receive(result, attempt: id)
            }
            phase = .recording
            status = "Recording…"
        } catch {
            complete(message: error.message)
        }
    }

    func stop() {
        guard phase == .recording, let id = attempt else { return }
        phase = .finishing
        status = "Finishing transcript…"
        // A final result may never arrive. Keep the latest usable partial.
        finishTimeout = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(2)) } catch { return }
            guard let self, self.attempt == id else { return }
            self.complete()
        }
        speech.finish()
    }

    func discard(message: LocalizedStringResource) {
        guard phase != .idle, phase != .closed else { return }
        transcript = ""
        complete(message: message)
    }

    func close() {
        guard phase != .closed else { return }
        resetCapture()
        transcript = ""
        status = nil
        phase = .closed
    }

    func takeTranscript() -> String? {
        guard canInsert else { return nil }
        let text = transcript
        close()
        return text
    }

    private func receive(_ result: ChatSpeechResult, attempt id: UUID) {
        guard attempt == id else { return }
        if result.audioConfigurationChanged {
            discard(message: "Audio input changed. Tap Record to start again.")
            return
        }
        if let text = result.text?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
            transcript = text
        }
        if result.isFinal && !transcript.isEmpty {
            complete()
        } else if result.failed {
            complete(message: transcript.isEmpty
                     ? "Couldn’t recognize speech. Try recording again."
                     : "Speech recognition ended early. You can use the text captured so far.")
        } else if result.isFinal {
            complete()
        }
    }

    private func complete(message: LocalizedStringResource? = nil) {
        resetCapture()
        phase = transcript.isEmpty ? .idle : .review
        status = message ?? (transcript.isEmpty ? "No speech heard. Try recording again." : "Transcript ready.")
    }

    private func resetCapture() {
        attempt = nil
        finishTimeout?.cancel()
        finishTimeout = nil
        speech.cancel()
    }
}

struct ChatSpeechResult: Sendable {
    var text: String?
    var isFinal = false
    var failed = false
    var audioConfigurationChanged = false
}

enum ChatSpeechStartError: Error {
    case unsupportedLocale, recognizerUnavailable, microphoneUnavailable

    var message: LocalizedStringResource {
        switch self {
        case .unsupportedLocale: "On-device dictation is unavailable in your current language."
        case .recognizerUnavailable: "Speech recognition is unavailable right now. Try again."
        case .microphoneUnavailable: "The microphone is unavailable right now. Try again."
        }
    }
}

@MainActor
protocol ChatSpeechCapture {
    func requestSpeechPermission() async -> Bool
    func requestMicrophonePermission() async -> Bool
    func start(locale: Locale, onResult: @escaping @MainActor @Sendable (ChatSpeechResult) -> Void) throws(ChatSpeechStartError)
    func finish()
    func cancel()
}
