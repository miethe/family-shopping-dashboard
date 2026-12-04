import FamilyGiftingKit
import SwiftUI

enum GiftLookupEntry: Equatable {
    case hidden, search, premium

    init(availability: GiftLookupAvailability?, visible: Bool) {
        guard visible else { self = .hidden; return }
        switch availability {
        case .available: self = .search
        case .premiumRequired: self = .premium
        case .off, nil: self = .hidden
        }
    }
}

struct PremiumPill: View {
    var body: some View {
        Text("Premium")
            .font(ConfettiFont.caption.weight(.bold))
            .foregroundStyle(ConfettiColor.ink)
            .padding(.horizontal, 10).padding(.vertical, 4)
            .background(ConfettiColor.butter, in: Capsule())
    }
}

struct DiscoveryPicture: View {
    let model: AppModel
    let path: String

    var body: some View {
        if model.fixture {
            let symbol = switch URL(string: path)?.lastPathComponent {
            case "blocks-side": "square.stack.3d.up"
            case "blocks-top": "square.grid.2x2"
            default: "shippingbox"
            }
            Image(systemName: symbol)
                .font(.system(size: 49, weight: .medium))
                .foregroundStyle(ConfettiColor.purple)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(ConfettiColor.lavender)
        } else if let url = giftImageURL(path, model: model) {
            ConfettiRemoteImage(url: url) {
                placeholder
            }
        } else {
            placeholder
        }
    }

    private var placeholder: some View {
        Image(systemName: "photo").foregroundStyle(ConfettiColor.muted)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(ConfettiColor.paper)
    }
}

struct GiftLookupView: View {
    let model: AppModel
    let entry: GiftLookupEntry
    let search: () async throws -> GiftLookupResponse
    let onAvailabilityChange: (GiftLookupAvailability) -> Void
    let onPicture: (String) async throws -> Void
    let onOffer: (GiftLookupOffer) async throws -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.confettiTheme) private var theme
    @State private var result: GiftLookupResponse?
    @State private var searchFailed = false
    @State private var applyFailed = false
    @State private var applying = false
    @State private var pickedPicture: String?
    @State private var pickedOffer: String?

    private var premium: Bool {
        if case .premiumRequired = result { return true }
        return entry == .premium
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button { dismiss() } label: { Image(systemName: "xmark") }
                .buttonStyle(ConfettiButtonStyle(.secondary))
                .accessibilityLabel("Close lookup")
                .disabled(applying)
                .padding(.horizontal, 20).padding(.vertical, 4)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(premium ? "Find pictures" : "Find pictures and prices")
                        .font(ConfettiFont.display)
                        .accessibilityAddTraits(.isHeader)
                    if premium {
                        explainer
                    } else if case let .results(results) = result {
                        resultsBody(results)
                    } else if searchFailed {
                        ErrorNotice(message: "Could not look this up.")
                    } else {
                        ProgressView("Looking up pictures and prices…")
                    }
                    if applyFailed { ErrorNotice(message: "Could not apply that choice. Try again.") }
                }
                .padding(20)
                .frame(maxWidth: 560, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            if premium {
                Divider()
                Button("Not now") { dismiss() }
                    .buttonStyle(ConfettiButtonStyle(.secondary, expands: true))
                    .padding(12)
            }
        }
        .foregroundStyle(ConfettiColor.ink)
        .background(theme.paper.ignoresSafeArea())
        .interactiveDismissDisabled(applying)
        .task {
            guard entry == .search, result == nil, !searchFailed else { return }
            do {
                let result = try await search()
                guard !Task.isCancelled else { return }
                self.result = result
                if case .premiumRequired = result { onAvailabilityChange(.premiumRequired) }
            } catch {
                guard !Task.isCancelled else { return }
                if let apiError = error as? APIError, case .server(_, let detail) = apiError, detail?.code == "FEATURE_OFF" {
                    onAvailabilityChange(.off)
                    dismiss()
                } else if (error as? APIError)?.isUnauthorized == true { model.handle(error) }
                else { searchFailed = true }
            }
        }
    }

    private var explainer: some View {
        VStack(alignment: .leading, spacing: 12) {
            Image(systemName: "gift")
                .font(.system(size: 44, weight: .semibold))
                .padding(16)
                .background(ConfettiColor.butter, in: RoundedRectangle(cornerRadius: 20))
                .rotationEffect(.degrees(-8))
                .frame(maxWidth: .infinity, minHeight: 175)
                .background(theme.accentSoft, in: RoundedRectangle(cornerRadius: 20))
                .accessibilityHidden(true)
            PremiumPill()
            Label("Find pictures for this gift.", systemImage: "square.grid.2x2")
            Label("See stores and prices together.", systemImage: "cart")
            Label("Choose what to keep.", systemImage: "checkmark")
        }
        .font(ConfettiFont.body)
    }

    @ViewBuilder private func resultsBody(_ result: GiftLookupResults) -> some View {
        if result.pictures.isEmpty && result.seenAt.isEmpty {
            Text("Nothing good found.").font(ConfettiFont.body)
        }
        if !result.pictures.isEmpty {
            Text("Pictures").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 88), spacing: 8)], spacing: 8) {
                ForEach(Array(result.pictures.enumerated()), id: \.element) { index, picture in
                    Button {
                        apply {
                            try await onPicture(picture)
                            pickedPicture = picture
                        }
                    } label: {
                        DiscoveryPicture(model: model, path: picture)
                            .frame(height: 86)
                            .clipped()
                            .clipShape(.rect(cornerRadius: 10))
                            .overlay(alignment: .topTrailing) {
                                if pickedPicture == picture { selectionCheck }
                            }
                            .overlay {
                                RoundedRectangle(cornerRadius: 10)
                                    .strokeBorder(pickedPicture == picture ? theme.accent : ConfettiColor.line)
                            }
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Use picture \(index + 1)")
                    .accessibilityAddTraits(pickedPicture == picture ? .isSelected : [])
                    .disabled(applying)
                }
            }
            Button("None of these") { dismiss() }
                .buttonStyle(ConfettiButtonStyle(.tertiary))
                .disabled(applying)
        }
        if !result.seenAt.isEmpty {
            Text("Seen at").font(ConfettiFont.heading).accessibilityAddTraits(.isHeader)
            ConfettiCard(padding: 10) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(result.seenAt) { offer in
                        if offer.id != result.seenAt.first?.id { Divider() }
                        HStack {
                            if case let .catalog(store) = offer.store {
                                CatalogMark(entry: store, client: model.client) { Image(systemName: "storefront") }
                                    .frame(width: 26, height: 26)
                                    .accessibilityHidden(true)
                            }
                            Text(offer.store.name).font(ConfettiFont.label)
                            Spacer(minLength: 4)
                            Text(pulledPrice(offer.price, currency: offer.currency, unsure: offer.priceUnsure))
                                .font(ConfettiFont.label)
                        }
                        if usablePulledPrice(offer.price, currency: offer.currency, unsure: offer.priceUnsure) != nil {
                            Button {
                                apply {
                                    try await onOffer(offer)
                                    pickedOffer = offer.id
                                }
                            } label: {
                                if pickedOffer == offer.id { Label("Price and store applied", systemImage: "checkmark") }
                                else { Text("Use price and store") }
                            }
                            .buttonStyle(ConfettiButtonStyle(.secondary))
                            .accessibilityIdentifier("lookup-use-offer")
                            .disabled(applying || pickedOffer == offer.id)
                        }
                    }
                }
            }
        }
        Text("Looked up \(result.lookedUpAt.formatted(.relative(presentation: .named)))")
            .font(ConfettiFont.caption)
            .foregroundStyle(ConfettiColor.muted)
    }

    private var selectionCheck: some View {
        Image(systemName: "checkmark")
            .font(.caption.bold())
            .foregroundStyle(.white)
            .padding(5)
            .background(theme.accent, in: Circle())
            .padding(4)
    }

    private func apply(_ choice: @escaping @MainActor () async throws -> Void) {
        guard !applying else { return }
        applying = true
        applyFailed = false
        Task {
            defer { applying = false }
            do { try await choice() }
            catch {
                if (error as? APIError)?.isUnauthorized == true { model.handle(error) }
                else { applyFailed = true }
            }
        }
    }
}
