import AVFAudio
import Foundation
import Speech
import Synchronization

@MainActor
final class AppleChatSpeechCapture: ChatSpeechCapture {
    private final class CaptureState: Sendable {
        let configurationChanged = Atomic(false)
    }

    private var recognizer: SFSpeechRecognizer?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var engine: AVAudioEngine?
    private var restoreAudioSession: (() -> Void)?
    private var capture: CaptureState?
    private var audioObservers: [NSObjectProtocol] = []

    isolated deinit { cancel() }

    func requestSpeechPermission() async -> Bool {
        await withCheckedContinuation { continuation in
            // Speech can invoke this callback off the main queue.
            SFSpeechRecognizer.requestAuthorization { @Sendable status in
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
            let capture = CaptureState()
            self.capture = capture
            let deliver: @MainActor @Sendable (ChatSpeechResult) -> Void = { [weak self] result in
                guard let self, self.capture === capture else { return }
                if capture.configurationChanged.load(ordering: .relaxed) {
                    self.cancel()
                    onResult(ChatSpeechResult(audioConfigurationChanged: true))
                } else {
                    onResult(result)
                }
            }
            observeAudioChanges(engine: engine, session: session, capture: capture, deliver: deliver)
            recognitionTask = recognizer.recognitionTask(with: request, resultHandler: Self.resultHandler(deliver))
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
        capture = nil
        stopAudio()
        recognitionTask?.cancel()
        recognitionTask = nil
        recognizer = nil
    }

    private func stopAudio() {
        for observer in audioObservers {
            NotificationCenter.default.removeObserver(observer)
        }
        audioObservers.removeAll()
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

    private func observeAudioChanges(
        engine: AVAudioEngine,
        session: AVAudioSession,
        capture: CaptureState,
        deliver: @escaping @MainActor @Sendable (ChatSpeechResult) -> Void
    ) {
        let configurationChanged: @Sendable () -> Void = {
            // Mark before hopping queues so an already queued Speech reply cannot win.
            capture.configurationChanged.store(true, ordering: .relaxed)
            // AVAudioEngine can deadlock if torn down inside its notification callback.
            DispatchQueue.main.async { deliver(ChatSpeechResult(audioConfigurationChanged: true)) }
        }
        let center = NotificationCenter.default
        audioObservers = [
            center.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { _ in
                configurationChanged()
            },
            center.addObserver(forName: AVAudioSession.routeChangeNotification, object: session, queue: nil) { notification in
                if notification.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
                    == AVAudioSession.RouteChangeReason.categoryChange.rawValue {
                    // The session's own setup can post this after observation begins.
                    let session = AVAudioSession.sharedInstance()
                    if session.category == .record, session.mode == .measurement, session.categoryOptions.isEmpty {
                        return
                    }
                }
                configurationChanged()
            }
        ]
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
