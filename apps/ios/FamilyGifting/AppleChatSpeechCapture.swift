import AVFAudio
import Foundation
import Speech

@MainActor
final class AppleChatSpeechCapture: ChatSpeechCapture {
    private var recognizer: SFSpeechRecognizer?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var engine: AVAudioEngine?
    private var restoreAudioSession: (() -> Void)?

    isolated deinit { cancel() }

    func requestSpeechPermission() async -> Bool {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status == .authorized)
            }
        }
    }

    func requestMicrophonePermission() async -> Bool {
        await AVAudioApplication.requestRecordPermission()
    }

    func start(
        locale: Locale,
        onResult: @escaping @MainActor @Sendable (ChatSpeechResult) -> Void
    ) throws(ChatSpeechStartError) {
        // The initializer can silently fall back to the keyboard dictation language.
        let language = locale.language.maximalIdentifier
        guard let supportedLocale = SFSpeechRecognizer.supportedLocales().first(where: {
            $0.language.maximalIdentifier == language
        }),
              let recognizer = SFSpeechRecognizer(locale: supportedLocale),
              recognizer.locale.language.maximalIdentifier == language,
              recognizer.supportsOnDeviceRecognition else {
            throw .unsupportedLocale
        }
        guard recognizer.isAvailable else { throw .recognizerUnavailable }

        let session = AVAudioSession.sharedInstance()
        let category = session.category
        let mode = session.mode
        let options = session.categoryOptions
        do {
            try session.setCategory(.record, mode: .measurement)
            restoreAudioSession = {
                try? session.setActive(false, options: .notifyOthersOnDeactivation)
                try? session.setCategory(category, mode: mode, options: options)
            }
            try session.setActive(true)
            guard session.isInputAvailable else { throw ChatSpeechStartError.microphoneUnavailable }

            let engine = AVAudioEngine()
            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else {
                throw ChatSpeechStartError.microphoneUnavailable
            }

            let request = SFSpeechAudioBufferRecognitionRequest()
            request.requiresOnDeviceRecognition = true
            request.shouldReportPartialResults = true
            request.taskHint = .dictation
            self.request = request
            self.recognizer = recognizer
            recognitionTask = recognizer.recognitionTask(with: request, resultHandler: Self.resultHandler(onResult))
            input.installTap(onBus: 0, bufferSize: 1024, format: format, block: Self.audioTap(request))
            self.engine = engine
            engine.prepare()
            try engine.start()
        } catch {
            cancel()
            throw .microphoneUnavailable
        }
    }

    func finish() {
        stopAudio()
        recognitionTask?.finish()
    }

    func cancel() {
        stopAudio()
        recognitionTask?.cancel()
        recognitionTask = nil
        recognizer = nil
    }

    private func stopAudio() {
        if let engine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
            self.engine = nil
        }
        request?.endAudio()
        request = nil
        restoreAudioSession?()
        restoreAudioSession = nil
    }

    // The audio tap runs on a realtime thread. Forward buffers directly to Speech.
    private nonisolated static func audioTap(_ request: SFSpeechAudioBufferRecognitionRequest) -> AVAudioNodeTapBlock {
        { buffer, _ in request.append(buffer) }
    }

    private nonisolated static func resultHandler(
        _ onResult: @escaping @MainActor @Sendable (ChatSpeechResult) -> Void
    ) -> (SFSpeechRecognitionResult?, (any Error)?) -> Void {
        { result, error in
            let snapshot = ChatSpeechResult(
                text: result?.bestTranscription.formattedString,
                isFinal: result?.isFinal == true,
                failed: error != nil
            )
            DispatchQueue.main.async { onResult(snapshot) }
        }
    }
}
