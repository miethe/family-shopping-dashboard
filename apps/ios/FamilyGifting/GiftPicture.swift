import FamilyGiftingKit
import SwiftUI

struct CatalogMark<Fallback: View>: View {
    let entry: CatalogEntry
    let client: APIClient
    @ViewBuilder let fallback: () -> Fallback
    @State private var loaded: (path: String, image: UIImage)?

    var body: some View {
        Group {
            if let loaded, loaded.path == entry.markUrl {
                Image(uiImage: loaded.image).resizable().scaledToFit()
            } else {
                fallback()
            }
        }
        .task(id: entry.markUrl) {
            loaded = nil
            guard let path = entry.markUrl, let data = try? await client.catalogMarkData(at: path),
                  let image = UIImage(data: data), !Task.isCancelled else { return }
            loaded = (path, image)
        }
    }
}

struct GiftPicture: View {
    let model: AppModel
    let imageURL: String?
    let state: ClosetState
    var brand: CatalogEntry?
    var tint = ConfettiColor.selected
    var localPhoto: UIImage?

    init(model: AppModel, imageURL: String?, state: ClosetState, brand: CatalogEntry? = nil,
         tint: Color = ConfettiColor.selected, localPhoto: UIImage? = nil) {
        self.model = model
        self.imageURL = imageURL
        self.state = state
        self.brand = brand
        self.tint = tint
        self.localPhoto = localPhoto
    }

    init(model: AppModel, gift: Gift) {
        self.init(model: model, imageURL: gift.imageUrl, state: ClosetState(status: gift.planningStatus), brand: gift.brand)
    }

    var body: some View {
        let frame = RoundedRectangle(cornerRadius: ConfettiRadius.medium)
        let url = giftImageURL(imageURL, model: model)
        let kind = GiftPictureKind.choose(hasPhoto: url != nil || localPhoto != nil, state: state, hasBrand: brand != nil)
        GeometryReader { geometry in
            let side = min(geometry.size.width, geometry.size.height)
            SwiftUI.Group {
                if let localPhoto, kind == .photo {
                    Image(uiImage: localPhoto).resizable().scaledToFill()
                } else if let url, kind == .photo {
                    ConfettiRemoteImage(url: url) { fallback(side: side) }
                } else {
                    fallback(side: side)
                }
            }
            .frame(width: geometry.size.width, height: geometry.size.height)
        }
        .clipShape(frame)
        .overlay { frame.strokeBorder(ConfettiColor.line).allowsHitTesting(false) }
        .accessibilityHidden(true)
    }

    @ViewBuilder private func fallback(side: CGFloat) -> some View {
        switch GiftPictureKind.choose(hasPhoto: false, state: state, hasBrand: brand != nil) {
        case .photo, .plain:
            drawing("gift", size: side * 0.44)
                .foregroundStyle(ConfettiColor.purple)
                .background(tint)
        case .idea:
            drawing("lightbulb", size: side * 0.44)
                .foregroundStyle(ConfettiColor.purple)
                .background(ConfettiColor.lavender)
                .overlay {
                    RoundedRectangle(cornerRadius: ConfettiRadius.medium)
                        .inset(by: 2)
                        .strokeBorder(ConfettiColor.purple.opacity(0.65), style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
                }
        case .parcel:
            drawing("gift", size: side * 0.61)
                .foregroundStyle(ConfettiColor.ink)
                .background(tint)
                .overlay(alignment: .bottomTrailing) {
                    Image(systemName: state == .given ? "checkmark" : "tag")
                        .font(.system(size: min(18, side * 0.2), weight: .bold))
                        .padding(4)
                        .background(ConfettiColor.paper, in: RoundedRectangle(cornerRadius: 4))
                        .padding(3)
                }
        case .brand:
            if let brand {
                CatalogMark(entry: brand, client: model.client) {
                    Text(brand.name)
                        .font(ConfettiFont.subheading)
                        .foregroundStyle(ConfettiColor.ink)
                        .multilineTextAlignment(.center)
                        .minimumScaleFactor(0.4)
                        .lineLimit(3)
                }
                .padding(side * 0.13)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(ConfettiColor.butter.opacity(0.48))
            }
        }
    }

    private func drawing(_ symbol: String, size: CGFloat) -> some View {
        Image(systemName: symbol)
            .font(.system(size: size, weight: .medium))
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
