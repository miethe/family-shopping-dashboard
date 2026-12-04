import FamilyGiftingKit
import SwiftUI

enum GiftLinkReview: Equatable {
    case loading, offered, refused, dismissed

    static let refusalMessage = "That shop would not share details. We kept the link."

    init(_ preview: GiftLinkPreview) {
        self = preview.status == .preview ? .offered : .refused
    }
}

func pulledPrice(_ price: Decimal, currency: String?, unsure: Bool) -> String {
    let amount = currency.map { price.formatted(.currency(code: $0)) } ?? GiftSheetDraft.priceText(price)
    return unsure ? "\(amount) · Unsure" : amount
}

func usablePulledPrice(_ price: Decimal?, currency: String?, unsure: Bool) -> Decimal? {
    guard !unsure, currency == "USD", let price,
          GiftSheetDraft.amount(GiftSheetDraft.priceText(price)) == price else { return nil }
    return price
}

struct GiftLinkCard: View {
    let model: AppModel
    let preview: GiftLinkPreview
    let onConfirm: () -> Void
    let onFix: () -> Void

    var body: some View {
        ConfettiCard(padding: 10) {
            VStack(alignment: .leading, spacing: 8) {
                if let picture = preview.imageUrl {
                    DiscoveryPicture(model: model, path: picture)
                        .frame(height: 126)
                        .clipped()
                        .clipShape(.rect(cornerRadius: 10))
                        .accessibilityHidden(true)
                }
                if let title = preview.title { Text(title).font(ConfettiFont.subheading) }
                HStack {
                    if let store = preview.store {
                        CatalogMark(entry: store, client: model.client) {
                            Image(systemName: "storefront").foregroundStyle(ConfettiColor.muted)
                        }
                        .frame(width: 26, height: 26)
                        .accessibilityHidden(true)
                    }
                    Text(preview.store?.name ?? URL(string: preview.url)?.host ?? preview.url)
                        .font(ConfettiFont.detail)
                        .foregroundStyle(ConfettiColor.muted)
                    Spacer(minLength: 4)
                    if let price = preview.price {
                        Text(pulledPrice(price, currency: preview.currency, unsure: preview.priceUnsure == true))
                            .font(ConfettiFont.label)
                    }
                }
                let buttons = [GridItem(.adaptive(minimum: 137), spacing: 6)]
                LazyVGrid(columns: buttons, spacing: 6) {
                    Button("Looks right", action: onConfirm)
                        .buttonStyle(ConfettiButtonStyle(expands: true))
                    Button("Fix something", action: onFix)
                        .buttonStyle(ConfettiButtonStyle(.secondary, expands: true))
                }
            }
        }
    }
}
