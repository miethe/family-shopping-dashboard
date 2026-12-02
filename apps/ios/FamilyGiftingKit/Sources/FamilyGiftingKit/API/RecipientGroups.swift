import Foundation

public enum RecipientGroupShape: String, Codable, CaseIterable, Identifiable, Sendable {
    case perPerson = "per_person"
    case sharedPot = "shared_pot"
    case exchange

    public var id: Self { self }
    public var title: String {
        switch self {
        case .perPerson: "Per person"
        case .sharedPot: "Shared pot"
        case .exchange: "Exchange"
        }
    }
}

public struct RecipientGroupInput: Encodable, Sendable {
    public let name: String
    public let shape: RecipientGroupShape
    public let countTarget: Int?
    public let moneyTarget: Decimal?
    public let memberIds: [Int]

    public init(name: String, shape: RecipientGroupShape, countTarget: Int?,
                moneyTarget: Decimal?, memberIds: [Int]) {
        self.name = name
        self.shape = shape
        self.countTarget = countTarget
        self.moneyTarget = moneyTarget
        self.memberIds = memberIds
    }
}

public struct GroupProgress: Decodable, Sendable {
    public let bought: Int
    public let plannedCount: Int
    @Money public var spent: Decimal
    @Money public var planned: Decimal
}

public struct GroupPerson: Decodable, Identifiable, Sendable {
    public var id: Int { personId }
    public let personId: Int
    public let personName: String
    public let photoUrl: String?
    public let isOwn: Bool
    public let gifts: [ClosetGift]
    public let progress: GroupProgress?
    public let countTarget: Int?
    @OptionalMoney public var moneyTarget: Decimal?
}

public struct GroupFairness: Decodable, Sendable {
    public let ahead: String
    public let behind: String
    public let count: Int
    @Money public var money: Decimal
}

public struct RecipientGroupCard: Decodable, Identifiable, Sendable {
    public let id: String
    public let name: String
    public let shape: RecipientGroupShape
    public let isKids: Bool
    public let people: [GroupPerson]
    public let progress: GroupProgress?
    public let countTarget: Int?
    @OptionalMoney public var moneyTarget: Decimal?
    public let unitCountTarget: Int?
    @OptionalMoney public var unitMoneyTarget: Decimal?
    public let covered: Int?
    public let eligible: Int?
    public let fairness: GroupFairness?
}

public struct BudgetSegment: Decodable, Identifiable, Sendable {
    public let id: String
    public let name: String
    @Money public var spent: Decimal
    @Money public var planned: Decimal
}

public struct GroupCandidate: Decodable, Identifiable, Sendable {
    public let id: Int
    public let name: String
    public let photoUrl: String?
}

public struct RecipientGroupsPlan: Decodable, Sendable {
    public let name: String
    public let date: CalendarDate
    public let closed: Bool
    @OptionalMoney public var budgetTotal: Decimal?
    public let total: GroupProgress
    public let segments: [BudgetSegment]
    public let groups: [RecipientGroupCard]
    public let ungrouped: [GroupPerson]
    public let candidates: [GroupCandidate]
}

extension APIClient {
    public func recipientGroups(eventID: Int) async throws -> RecipientGroupsPlan {
        try await request("/api/v1/gifting/occurrences/\(eventID)/groups")
    }

    public func recipientBudgets(eventID: Int) async throws -> RecipientGroupsPlan {
        try await request("/api/v1/gifting/occurrences/\(eventID)/budgets")
    }

    public func createRecipientGroup(eventID: Int, input: RecipientGroupInput) async throws -> RecipientGroupsPlan {
        try await request(
            "/api/v1/gifting/occurrences/\(eventID)/groups", method: "POST",
            body: WireFormat.encoder().encode(input)
        )
    }
}
