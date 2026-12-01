#if canImport(SwiftUI)
import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

/// Uses the API session for stored uploads, including older absolute upload URLs.
public struct ConfettiRemoteImage<Fallback: View>: View {
    let url: URL
    let fallback: () -> Fallback
    @Environment(\.confettiMediaClient) private var client
    @Environment(\.confettiMediaOrigin) private var origin
    @State private var loaded: (url: URL, image: Image)?

    public init(url: URL, @ViewBuilder fallback: @escaping () -> Fallback) {
        self.url = url
        self.fallback = fallback
    }

    public var body: some View {
        if let path = uploadPath {
            SwiftUI.Group {
                if let loaded, loaded.url == url {
                    loaded.image.resizable().scaledToFill()
                } else {
                    fallback()
                }
            }
            .task(id: url) {
                loaded = nil
                guard let client, let data = try? await client.uploadImageData(at: path),
                      !Task.isCancelled else { return }
                #if canImport(UIKit)
                if let image = UIImage(data: data) { loaded = (url, Image(uiImage: image)) }
                #elseif canImport(AppKit)
                if let image = NSImage(data: data) { loaded = (url, Image(nsImage: image)) }
                #endif
            }
        } else {
            AsyncImage(url: url) { phase in
                if let image = phase.image { image.resizable().scaledToFill() }
                else { fallback() }
            }
        }
    }

    private var uploadPath: String? {
        let path = url.path
        guard path.range(of: #"^/uploads/[A-Za-z0-9_-]+\.(jpg|jpeg|png|gif|webp|heic|heif)$"#,
                         options: .regularExpression) != nil else { return nil }
        let sameOrigin = url.scheme == origin?.scheme && url.host == origin?.host && url.port == origin?.port
        let legacy = path.range(of: #"^/uploads/[0-9a-f]{32}\."#, options: .regularExpression) != nil
        return sameOrigin || legacy ? path : nil
    }
}
#endif
