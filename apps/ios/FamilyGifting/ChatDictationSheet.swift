import AVFAudio
import SwiftUI
import UIKit

@MainActor
struct ChatDictationSheet: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.locale) private var locale
    @StateObject private var dictation = ChatDictation(speech: AppleChatSpeechCapture())
    private let onInsert: (String) -> Void

    init(onInsert: @escaping (String) -> Void) {
        self.onInsert = onInsert
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let status = dictation.status {
                        Text(status).foregroundStyle(.secondary)
                    }

                    if !dictation.transcript.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Transcript")
                                .font(.headline)
                                .accessibilityAddTraits(.isHeader)
                            Text(dictation.transcript)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(.secondary.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
                    }

                    if dictation.phase == .recording {
                        Button("Stop", systemImage: "stop.fill", action: dictation.stop)
                            .buttonStyle(.borderedProminent)
                            .controlSize(.large)
                    } else if dictation.canRecord {
                        Button(dictation.canInsert ? "Record again" : "Record", systemImage: "mic.fill") {
                            Task {
                                guard UIApplication.shared.applicationState != .background else { return }
                                await dictation.record(locale: locale)
                            }
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.large)
                    }

                    if dictation.canInsert {
                        Button {
                            guard let transcript = dictation.takeTranscript() else { return }
                            onInsert(transcript)
                            dismiss()
                        } label: {
                            Text("Use transcript").frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.borderedProminent)
                        .controlSize(.large)
                        .accessibilityHint("Adds the text to your chat draft")
                    }
                }
                .frame(maxWidth: 540, alignment: .leading)
                .padding()
                .frame(maxWidth: .infinity)
            }
            .navigationTitle("Dictate message")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") {
                        dictation.close()
                        dismiss()
                    }
                    .frame(minHeight: 44)
                }
            }
        }
        .presentationDetents(dynamicTypeSize.isAccessibilitySize ? [.large] : [.medium, .large])
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in
            dictation.discard(message: "Recording cleared. Tap Record to start again.")
        }
        .onReceive(NotificationCenter.default.publisher(for: AVAudioSession.interruptionNotification)) { notification in
            if notification.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt == AVAudioSession.InterruptionType.began.rawValue {
                dictation.discard(message: "Recording interrupted. Tap Record to start again.")
            }
        }
        .onChange(of: dictation.status) { _, status in
            if let status {
                AccessibilityNotification.Announcement(String(localized: status)).post()
            }
        }
        // Also runs when the authenticated presenter is removed at sign-out.
        .onDisappear { dictation.close() }
    }
}
