import Foundation

public struct GiftUpdate: Encodable, Sendable {
    public enum Field: String, CodingKey, Sendable {
        case name, url, notes, price, status, personIds, storeIds, brandId, occurrenceId, addOnly, imageUrl
        case purchaserId, quantity, salePrice, purchaseDate, additionalUrls, description, priority, source
    }

    public var name: String?
    public var url: String?
    public var notes: String?
    public var price: Decimal?
    public var status: GiftStatus?
    public var personIds: [Int]?
    public var storeIds: [Int]?
    public var brandId: Int?
    public var addOnly: Bool?
    public var occurrenceId: Int?
    public var imageUrl: String?
    public var purchaserId: Int?
    public var quantity: Int?
    public var salePrice: Decimal?
    public var purchaseDate: CalendarDate?
    public var additionalUrls: [LabeledLink]?
    public var description: String?
    public var priority: GiftPriority?
    public var source: String?
    public var clearing: Set<Field> = []

    public init(name: String? = nil, url: String? = nil, notes: String? = nil, price: Decimal? = nil, status: GiftStatus? = nil) {
        self.name = name
        self.url = url
        self.notes = notes
        self.price = price
        self.status = status
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.container(keyedBy: Field.self)
        for field in clearing { try container.encodeNil(forKey: field) }
        try container.encodeIfPresent(name, forKey: .name)
        try container.encodeIfPresent(url, forKey: .url)
        try container.encodeIfPresent(notes, forKey: .notes)
        try container.encodeIfPresent(price, forKey: .price)
        try container.encodeIfPresent(status, forKey: .status)
        try container.encodeIfPresent(personIds, forKey: .personIds)
        try container.encodeIfPresent(storeIds, forKey: .storeIds)
        try container.encodeIfPresent(brandId, forKey: .brandId)
        try container.encodeIfPresent(addOnly, forKey: .addOnly)
        try container.encodeIfPresent(occurrenceId, forKey: .occurrenceId)
        try container.encodeIfPresent(imageUrl, forKey: .imageUrl)
        try container.encodeIfPresent(purchaserId, forKey: .purchaserId)
        try container.encodeIfPresent(quantity, forKey: .quantity)
        try container.encodeIfPresent(salePrice, forKey: .salePrice)
        try container.encodeIfPresent(purchaseDate, forKey: .purchaseDate)
        try container.encodeIfPresent(additionalUrls, forKey: .additionalUrls)
        try container.encodeIfPresent(description, forKey: .description)
        try container.encodeIfPresent(priority, forKey: .priority)
        try container.encodeIfPresent(source, forKey: .source)
    }
}

public struct IdeaConversion: Decodable, Sendable {
    public let id: Int
    public let giftId: Int
    public let status: GiftStatus
}

public extension APIClient {
    func updateGift(id: Int, _ input: GiftUpdate) async throws -> Gift {
        try await request("/api/v1/gifts/\(id)", method: "PATCH", body: WireFormat.encoder().encode(input))
    }

    /// Inbox identities refer to list items, each of which has its own lifecycle.
    func selectIdea(id: Int) async throws -> IdeaConversion {
        let input = GiftUpdate(status: .selected)
        return try await request("/api/v1/list-items/\(id)/status", method: "PUT", body: WireFormat.encoder().encode(input))
    }
}

public extension Gift {
    /// For gifts without holiday placements, list statuses can advance the catalog stage.
    var planningStatus: GiftStatus {
        if statusHolidays?.isEmpty == false { return status }
        return GiftStatus.allCases.last { stage in
            stage == status || listItems.contains { $0.status == stage.rawValue }
        } ?? status
    }
}

public extension IdeaInbox {
    func removingIdea(id: Int) -> IdeaInbox {
        guard ideas.contains(where: { $0.id == id }) else { return self }
        return IdeaInbox(ideas: ideas.filter { $0.id != id }, total: max(0, total - 1))
    }
}

public extension Gift {
    /// Recipient links win over legacy person links when both are present.
    var recipientIds: [Int] {
        giftPeople.isEmpty ? personIds : giftPeople.filter { $0.role == "recipient" }.map(\.personId)
    }

    func isPlaced(inEvent eventID: Int) -> Bool {
        statusHolidays?.contains { $0.id == eventID } == true
    }
}

public extension Array where Element == Gift {
    /// A person's saved gifts that could still go into this event's plan.
    func unplacedIdeas(for personID: Int) -> [Gift] {
        filter { gift in
            gift.status != .received && gift.recipientIds.contains(personID) && gift.statusHolidays?.isEmpty != false
        }
    }
}

public extension APIClient {
    func eventIdeas(for personID: Int) async throws -> [Gift] {
        let revision = sessionRevision
        var ideas: [Gift] = []
        var cursor: Int?
        var seen = Set<Int>()
        repeat {
            try Task.checkCancellation()
            let page = try await gifts(cursor: cursor, personIds: [personID])
            guard revision == sessionRevision else { throw APIError.sessionChanged }
            ideas += page.items.unplacedIdeas(for: personID)
            guard page.hasMore else { break }
            guard let next = page.nextCursor, seen.insert(next).inserted else { throw APIError.invalidPayload }
            cursor = next
        } while true
        return ideas
    }
}
