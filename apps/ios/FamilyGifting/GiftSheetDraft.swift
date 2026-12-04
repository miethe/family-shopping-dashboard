import FamilyGiftingKit
import Foundation

enum GiftStep: Int, CaseIterable, Identifiable {
    case recipient, store, brand, price, picture

    var id: Self { self }

    var question: String {
        switch self {
        case .recipient: "What is it, and who is it for?"
        case .store: "Where is it from?"
        case .brand: "What brand?"
        case .price: "Price and where it stands"
        case .picture: "Picture"
        }
    }

    var rowTitle: String {
        switch self {
        case .recipient: "Name and who"
        case .store: "Store"
        case .brand: "Brand"
        case .price: "Price and status"
        case .picture: "Picture"
        }
    }
}

struct GiftSheetDraft {
    private(set) var step: GiftStep = .recipient
    var name: String
    var url: String
    var personIds: [Int]
    var stores: [CatalogEntry]
    var brand: CatalogEntry?
    var automaticBrand: Bool
    var price: String
    var status: GiftStatus
    var occurrenceId: Int?
    var imageUrl: String?
    var photo: Data?
    var uploadedPhoto: String?

    init(gift: Gift? = nil) {
        name = gift?.name ?? ""
        url = gift?.url ?? ""
        personIds = gift.map { $0.giftPeople.isEmpty ? $0.personIds : $0.giftPeople.filter { $0.role == "recipient" }.map(\.personId) } ?? []
        stores = gift?.stores.map { CatalogEntry(id: $0.id, name: $0.name) } ?? []
        brand = gift?.brand
        automaticBrand = gift == nil
        price = gift?.price.map(Self.priceText) ?? ""
        status = gift?.planningStatus ?? .idea
        occurrenceId = gift?.statusHolidays?.first?.id
        imageUrl = gift?.imageUrl
    }

    var validName: Bool { (1...255).contains(name.trimmed.count) }
    var canSave: Bool { validName && validLink && validPrice }
    var canSkip: Bool { step != .recipient }
    var validLink: Bool { url.trimmed.isEmpty || normalizedLink != nil }
    var validPrice: Bool { price.trimmed.isEmpty || Self.amount(price) != nil }

    var normalizedLink: String? {
        Self.normalizedLink(url)
    }

    mutating func next() {
        guard step != .recipient || (validName && validLink) else { return }
        if let next = GiftStep(rawValue: step.rawValue + 1) { step = next }
    }

    mutating func skip() {
        if canSkip { next() }
    }

    mutating func back() {
        if let previous = GiftStep(rawValue: step.rawValue - 1) { step = previous }
    }

    func suggestedBrand(in directory: [CatalogEntry]) -> CatalogEntry? {
        directory.filter { name.localizedCaseInsensitiveContains($0.name) }
            .max { $0.name.count < $1.name.count }
    }

    func resolvedBrand(in directory: [CatalogEntry]) -> CatalogEntry? {
        automaticBrand ? suggestedBrand(in: directory) : brand
    }

    func summary(for step: GiftStep, recipients: [String], holidays: [GiftStatusHoliday]) -> String {
        switch step {
        case .recipient: ([name] + recipients).joined(separator: " · ")
        case .store: stores.map(\.name).joined(separator: ", ").nonempty ?? "No store"
        case .brand: brand?.name ?? "No brand"
        case .price:
            ([Self.amount(price).map(money), status.sheetTitle].compactMap { $0 } + holidays.map(\.name))
                .joined(separator: " · ")
        case .picture:
            switch GiftPictureKind.choose(hasPhoto: imageUrl != nil, state: ClosetState(status: status), hasBrand: brand != nil) {
            case .photo: "Photo"
            case .idea: "Idea outline"
            case .parcel: "Parcel"
            case .brand: "Brand picture"
            case .plain: "Gift drawing"
            }
        }
    }

    static func priceText(_ amount: Decimal) -> String {
        amount.formatted(.number.grouping(.never))
    }

    static func amount(_ text: String) -> Decimal? {
        let point = Locale.current.decimalSeparator ?? "."
        let value = text.trimmed.replacingOccurrences(of: point, with: ".")
        guard value.wholeMatch(of: /(?:[0-9]+(?:\.[0-9]{0,2})?|\.[0-9]{1,2})/) != nil else { return nil }
        return Decimal(string: value, locale: Locale(identifier: "en_US_POSIX"))
    }

    static func normalizedLink(_ text: String) -> String? {
        let value = text.trimmed
        guard !value.isEmpty, value.count <= 2048,
              !value.contains(where: { $0.isWhitespace || $0 == "\\" }) else { return nil }
        return storeURL(value.contains("://") ? value : "https://" + value)?.absoluteString
    }
}

extension GiftStatus {
    var sheetTitle: String {
        switch self {
        case .idea: "Idea"
        case .selected: "To buy"
        case .purchased: "Bought"
        case .received: "Received"
        }
    }
}

extension GiftSheetDraft {
    mutating func confirmLink(_ preview: GiftLinkPreview) {
        guard preview.status == .preview else { return }
        if name.trimmed.isEmpty, let title = preview.title {
            name = String(title.prefix(255))
        }
        if let image = preview.imageUrl { pickPicture(image) }
        if let amount = usablePulledPrice(preview.price, currency: preview.currency, unsure: preview.priceUnsure != false) {
            price = Self.priceText(amount)
        }
        if let store = preview.store { addStore(store) }
        if let brand = preview.brandGuess {
            automaticBrand = false
            self.brand = brand
        }
    }

    mutating func pickPicture(_ image: String) {
        imageUrl = image
        photo = nil
        uploadedPhoto = nil
    }

    mutating func pickOffer(price: Decimal, store: CatalogEntry) {
        self.price = Self.priceText(price)
        addStore(store)
    }

    private mutating func addStore(_ entry: CatalogEntry) {
        if !stores.contains(where: { $0.id == entry.id }) { stores.append(entry) }
    }
}
