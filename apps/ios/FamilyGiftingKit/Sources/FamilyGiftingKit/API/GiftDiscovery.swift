import Foundation

public struct GiftLinkPreview: Decodable, Sendable {
    public let status: Status
    public let url: String
    public let title: String?
    public let imageUrl: String?
    @OptionalMoney public var price: Decimal?
    public let priceUnsure: Bool?
    public let currency: String?
    public let store: CatalogEntry?
    public let brandGuess: CatalogEntry?

    public enum Status: String, Decodable, Sendable {
        case preview
        case shopRefused = "shop_refused"
    }

    public init(url: String, title: String?, imageUrl: String?, price: Decimal?, currency: String?) {
        self.status = .preview
        self.url = url
        self.title = title
        self.imageUrl = imageUrl
        self._price = OptionalMoney(wrappedValue: price)
        self.currency = currency
        self.priceUnsure = false
        self.store = nil
        self.brandGuess = nil
    }
}

public enum GiftLookupAvailability: String, Decodable, Sendable {
    case off, available
    case premiumRequired = "premium_required"
}

public struct GiftLookupDraft: Encodable, Sendable {
    public let name: String
    public let brandId: Int?
    public let storeId: Int?

    public init(name: String, brandId: Int?, storeId: Int?) {
        self.name = name
        self.brandId = brandId
        self.storeId = storeId
    }
}

public enum GiftLookupStore: Decodable, Sendable {
    case catalog(CatalogEntry)
    case name(String)

    public init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer()
        if let name = try? value.decode(String.self) { self = .name(name) }
        else { self = .catalog(try value.decode(CatalogEntry.self)) }
    }

    public var name: String {
        switch self {
        case .catalog(let entry): entry.name
        case .name(let name): name
        }
    }
}

public struct GiftLookupOffer: Decodable, Sendable, Identifiable {
    public let store: GiftLookupStore
    @Money public var price: Decimal
    public let priceUnsure: Bool
    public let currency: String?
    public let url: String
    public var id: String { url }
}

public enum GiftLookupResponse: Decodable, Sendable {
    case results(GiftLookupResults)
    case premiumRequired

    private enum CodingKeys: String, CodingKey { case status }
    private enum Status: String, Decodable {
        case results
        case premiumRequired = "premium_required"
    }

    public init(from decoder: any Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        switch try values.decode(Status.self, forKey: .status) {
        case .results: self = .results(try GiftLookupResults(from: decoder))
        case .premiumRequired: self = .premiumRequired
        }
    }
}

public struct GiftLookupResults: Decodable, Sendable {
    public let pictures: [String]
    public let seenAt: [GiftLookupOffer]
    public let lookedUpAt: Date
}

public extension APIClient {
    func previewGiftLink(_ url: String) async throws -> GiftLinkPreview {
        try await request("/api/v1/gifts/preview", method: "POST", body: WireFormat.encoder().encode(["url": url]))
    }

    func giftLookupAvailability() async throws -> GiftLookupAvailability {
        struct Availability: Decodable { let status: GiftLookupAvailability }
        let result: Availability = try await request("/api/v1/gifts/lookup")
        return result.status
    }

    func lookupGift(id: Int) async throws -> GiftLookupResponse {
        try await request("/api/v1/gifts/\(id)/lookup", method: "POST")
    }

    func lookupGift(_ draft: GiftLookupDraft) async throws -> GiftLookupResponse {
        try await request("/api/v1/gifts/lookup", method: "POST", body: WireFormat.encoder().encode(draft))
    }
}
