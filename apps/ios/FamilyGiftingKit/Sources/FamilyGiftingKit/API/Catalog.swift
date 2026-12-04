import Foundation

public struct CatalogEntry: Codable, Identifiable, Equatable, Sendable {
    public let id: Int
    public let name: String
    public let markUrl: String?

    public init(id: Int, name: String, markUrl: String? = nil) {
        self.id = id
        self.name = name
        self.markUrl = markUrl
    }
}

public enum CatalogKind: String, CaseIterable, Sendable {
    case store, brand

    var path: String { "/api/v1/\(rawValue)s" }

    public var starterNames: [String] {
        switch self {
        case .store: ["Amazon", "Target", "Walmart", "Etsy", "Best Buy", "Costco", "IKEA", "Barnes & Noble"]
        case .brand: ["Crayola", "LEGO", "Melissa & Doug", "Nintendo", "Fisher-Price", "Hasbro", "Jellycat", "Nike"]
        }
    }
}

public struct ViewerPersonBinding: Decodable, Sendable {
    public let viewerPersonId: Int?
}

public extension APIClient {
    func viewerPersonBinding() async throws -> ViewerPersonBinding {
        try await request("/api/v1/person-bindings")
    }

    func catalog(_ kind: CatalogKind) async throws -> [CatalogEntry] {
        var entries: [CatalogEntry] = []
        var cursor: Int?
        repeat {
            var query = [URLQueryItem(name: "limit", value: "100")]
            if let cursor { query.append(URLQueryItem(name: "cursor", value: String(cursor))) }
            let page: Page<CatalogEntry> = try await request(kind.path, query: query)
            entries.append(contentsOf: page.items)
            guard page.hasMore, let next = page.nextCursor, next != cursor else { break }
            cursor = next
        } while true
        return entries
    }

    func catalogRecents(_ kind: CatalogKind) async throws -> [CatalogEntry] {
        try await request(kind.path + "/recents")
    }

    func createCatalogEntry(_ kind: CatalogKind, name: String) async throws -> CatalogEntry {
        let body = try WireFormat.encoder().encode(["name": name])
        return try await request(kind.path, method: "POST", body: body)
    }
}
