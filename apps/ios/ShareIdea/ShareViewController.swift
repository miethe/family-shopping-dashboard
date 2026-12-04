import GiftingExtensions
import SwiftUI
import UIKit
import UniformTypeIdentifiers

final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        preferredContentSize = CGSize(width: 420, height: 450)
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        guard children.isEmpty else { return }
        let host = UIHostingController(rootView: ShareIdeaForm(
            store: ExtensionStore.shared(),
            draft: { [weak self] in await self?.sharedContent() ?? ShareContent() },
            finish: { [weak self] in self?.extensionContext?.completeRequest(returningItems: nil, completionHandler: nil) },
            cancel: { [weak self] in
                self?.extensionContext?.cancelRequest(withError: CocoaError(.userCancelled))
            }
        ))
        addChild(host)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor)
        ])
        host.didMove(toParent: self)
    }

    private func sharedContent() async -> ShareContent {
        let items = extensionContext?.inputItems.compactMap { $0 as? NSExtensionItem } ?? []
        var content = ShareContent()
        for item in items {
            content.name = item.attributedTitle?.string ?? content.name
            for provider in item.attachments ?? [] {
                if content.safariURL == nil, let fields = await provider.safariFields(),
                   let url = fields["url"].flatMap(SharedIdeaDraft.webURL) {
                    content.safariURL = url.absoluteString
                    content.product = SharedProduct(safariFields: fields)
                }
                if content.url.isEmpty, let value = await provider.sharedURL(),
                   let url = SharedIdeaDraft.webURL(value) {
                    content.url = url.absoluteString
                }
                if content.text.isEmpty, let text = await provider.sharedText() {
                    content.text = String(String.UnicodeScalarView(text.unicodeScalars.prefix(4_096)))
                }
            }
            if content.text.isEmpty, let text = item.attributedContentText?.string {
                content.text = String(String.UnicodeScalarView(text.unicodeScalars.prefix(4_096)))
            }
        }
        if let safariURL = content.safariURL {
            content.url = safariURL
            content.text = ""
        }
        let text = content.text.trimmingCharacters(in: .whitespacesAndNewlines)
        if content.url.isEmpty {
            let range = NSRange(text.startIndex..<text.endIndex, in: text)
            let link = SharedIdeaDraft.webURL(text) ?? (try? NSDataDetector(types: NSTextCheckingResult.CheckingType.link.rawValue))?
                .firstMatch(in: text, range: range)?.url.flatMap { SharedIdeaDraft.webURL($0.absoluteString) }
            if let link { content.url = link.absoluteString }
        }
        if content.name.isEmpty {
            if text.isEmpty || text == content.url {
                if let url = URL(string: content.url) {
                    let tail = url.lastPathComponent.replacingOccurrences(of: "-", with: " ")
                    content.name = tail.isEmpty || tail == "/" ? url.host ?? "" : tail
                }
            } else {
                content.name = String(text.split(whereSeparator: \.isNewline).first ?? "")
                    .trimmingCharacters(in: .whitespaces)
            }
        }
        content.name = String(String.UnicodeScalarView(content.name.unicodeScalars.prefix(255)))
        if text == content.url || text == content.name { content.text = "" }
        return content
    }
}

private extension NSItemProvider {
    @MainActor
    func safariFields() async -> [String: String]? {
        let identifier = UTType.propertyList.identifier
        guard hasItemConformingToTypeIdentifier(identifier) else { return nil }
        return await withCheckedContinuation { continuation in
            loadItem(forTypeIdentifier: identifier, options: nil) { item, _ in
                let payload: [String: Any]?
                if let data = item as? Data {
                    payload = (try? PropertyListSerialization.propertyList(from: data, format: nil)) as? [String: Any]
                } else {
                    payload = item as? [String: Any]
                }
                continuation.resume(returning: payload?[NSExtensionJavaScriptPreprocessingResultsKey] as? [String: String])
            }
        }
    }

    @MainActor
    func sharedURL() async -> String? {
        if canLoadObject(ofClass: NSURL.self) {
            let url: String? = await withCheckedContinuation { continuation in
                _ = loadObject(ofClass: NSURL.self) { item, _ in
                    continuation.resume(returning: (item as? NSURL)?.absoluteString)
                }
            }
            if let url { return url }
        }
        return await sharedString(type: .url)
    }

    @MainActor
    func sharedText() async -> String? {
        if canLoadObject(ofClass: NSString.self) {
            let text: String? = await withCheckedContinuation { continuation in
                _ = loadObject(ofClass: NSString.self) { item, _ in
                    continuation.resume(returning: (item as? NSString).map { $0 as String })
                }
            }
            if let text { return text }
        }
        return await sharedString(type: .plainText)
    }

    @MainActor
    func sharedString(type: UTType) async -> String? {
        guard hasItemConformingToTypeIdentifier(type.identifier) else { return nil }
        return await withCheckedContinuation { continuation in
            loadItem(forTypeIdentifier: type.identifier, options: nil) { item, _ in
                if let url = item as? URL {
                    continuation.resume(returning: url.absoluteString)
                } else if let data = item as? Data {
                    continuation.resume(returning: String(data: data.prefix(16_384), encoding: .utf8))
                } else {
                    continuation.resume(returning: item as? String)
                }
            }
        }
    }
}

private struct ShareContent {
    var name = ""
    var url = ""
    var text = ""
    var safariURL: String?
    var product: SharedProduct?
}

private struct ShareIdeaForm: View {
    let store: ExtensionStore?
    let draft: @MainActor () async -> ShareContent
    let finish: @MainActor () -> Void
    let cancel: @MainActor () -> Void

    @State private var content = ShareContent()
    @State private var binding: ShareBinding?
    @State private var ready = false
    @State private var error: String?
    @State private var saved = false

    var body: some View {
        NavigationStack {
            Form {
                if saved {
                    if content.url.isEmpty {
                        Label("Saved on this device", systemImage: "checkmark.circle.fill").font(.headline)
                        Text("Family Gifting will sync this idea when you open the app and connect to your server.")
                    } else {
                        Label("Ready to review", systemImage: "checkmark.circle.fill").font(.headline)
                        Text("Open Confetti to review this link in step 1.")
                    }
                } else if !ready {
                    ProgressView("Preparing idea…")
                } else if binding == nil {
                    Text(error ?? "Sign in to Family Gifting once, then share this idea again.")
                } else {
                    Section {
                        if content.url.isEmpty { TextField("Idea name", text: $content.name) }
                        TextField("Link (optional)", text: $content.url)
                            .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                        TextField("Notes (optional)", text: $content.text, axis: .vertical).lineLimit(2...4)
                    } footer: {
                        Text(content.url.isEmpty ? "The idea will be saved on this device first."
                             : "Review the link in Confetti before saving it as a gift.")
                    }
                    if let error { Text(error).foregroundStyle(.red) }
                }
            }
            .navigationTitle(content.url.isEmpty ? "Save a gift idea" : "Share to Confetti")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if saved {
                    ToolbarItem(placement: .confirmationAction) { Button("Done", action: finish) }
                } else {
                    ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: cancel) }
                    ToolbarItem(placement: .confirmationAction) {
                        Button(content.url.isEmpty ? "Save" : "Send to Confetti", action: save)
                            .disabled(binding == nil || !ready || (content.url.isEmpty &&
                                content.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
                    }
                }
            }
        }
        .task {
            guard !ready else { return }
            do {
                guard let store else { throw ExtensionStoreError.storage }
                binding = try store.binding()
            } catch { self.error = error.localizedDescription }
            if binding != nil { content = await draft() }
            ready = true
        }
    }

    private func save() {
        guard let store, let binding else { return }
        do {
            if content.url.isEmpty {
                let draft = try SharedIdeaDraft(name: content.name, url: nil, notes: content.text)
                try store.save(draft, using: binding)
            } else {
                let product = content.url == content.safariURL ? content.product : nil
                try store.saveGiftLink(url: content.url, notes: content.text, product: product, using: binding)
            }
            saved = true
        } catch { self.error = error.localizedDescription }
    }
}
