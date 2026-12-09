import Foundation

public enum FixtureScenario: String, CaseIterable, Sendable {
    case sample, empty, christmas
}

/// In-memory HTTP transport for previews, UI tests, and the app's demo launch modes.
public actor FixtureTransport: HTTPTransport {
    public static let token = "fixture-token"
    public static let recipientEventID = 9001
    private static let viewerPersonID = 1

    public let scenario: FixtureScenario
    private var fixtures: Object?
    private var appleLinked = false
    private var addedGifts: [Object] = []
    private var changed: [String: [Object]] = [:]
    private var occurrenceRecords: [Object] = []
    private var createdChristmas = false
    private var groupRecords: [Int: [Object]] = [:]
    private var addedCatalog: [CatalogKind: [Object]] = [:]
    private var matchedFixturePerson: Int?
    private let offlineWrites: Bool
    private let lookupAvailability: GiftLookupAvailability

    public init(scenario: FixtureScenario, offlineWrites: Bool = false,
                lookupAvailability: GiftLookupAvailability = .off) {
        self.offlineWrites = offlineWrites
        self.lookupAvailability = lookupAvailability
        self.scenario = scenario
    }

    public func send(_ request: URLRequest) async throws -> HTTPResponse {
        try Task.checkCancellation()
        guard let url = request.url else { throw APIError.invalidServerAddress }
        let path = url.path
        let method = request.httpMethod ?? "GET"
        if offlineWrites && method == "POST" && path == "/api/v1/gifts" { throw URLError(.notConnectedToInternet) }

        if path == "/health", method == "GET" {
            return try json(["status": "healthy", "db": "connected"])
        }
        if path == "/api/v1/auth/registration", method == "GET" {
            return try json(["open": true])
        }

        let fixtures = try loadFixtures()
        guard let user = fixtures["user"] as? Object else { throw APIError.invalidPayload }
        let token: Object = ["access_token": Self.token, "token_type": "bearer", "expires_in": 86_400]
        if path == "/api/v1/auth/register", method == "POST" {
            return try json(user, status: 201)
        }
        if path == "/api/v1/auth/login", method == "POST" {
            return try json(user.merging(["token": token], uniquingKeysWith: { _, new in new }))
        }

        if path.hasPrefix("/api/v1/catalog-marks/") { return try notFound() }

        guard request.value(forHTTPHeaderField: "Authorization") == "Bearer \(Self.token)" else {
            return try error(401, code: "UNAUTHORIZED", message: "Sign in to continue.")
        }

        if let response = try giftDiscovery(request, fixtures: fixtures) { return response }
        let query = FixtureQuery(url)
        if let response = try catalogResponse(request, query: query, fixtures: fixtures) { return response }
        if let response = try mutation(request, fixtures: fixtures) { return response }
        if path == "/api/v1/gifting/occurrences" && method == "GET" { return try json(occurrenceRecords) }
        if path.hasPrefix("/api/v1/gifting/occurrences/"), method == "GET" {
            let segments = path.split(separator: "/")
            if segments.count >= 5, let id = Int(segments[4]),
               let row = occurrenceRecords.first(where: { $0["id"] as? Int == id }) {
                if segments.count == 5 { return try json(row) }
                if segments.count == 6, let result = eventSurface(String(segments[5]), row: row, fixtures: fixtures) {
                    return try json(result)
                }
            }
        }
        switch (method, path) {
        case ("GET", "/api/v1/auth/me"):
            return try json(user)
        case ("GET", "/api/v1/auth/apple/link"),
             ("POST", "/api/v1/auth/apple/link"),
             ("DELETE", "/api/v1/auth/apple/link"):
            if method != "GET" { appleLinked = method == "POST" }
            return try json(["linked": appleLinked, "can_unlink": appleLinked])
        case ("POST", "/api/v1/auth/refresh"):
            return try json(token)
        case ("GET", "/api/v1/dashboard"):
            let key = scenario == .christmas ? "christmas_dashboard" : "sample_dashboard"
            return try json(scenario == .empty ? emptyDashboard : fixtures[key] ?? emptyDashboard)
        case ("GET", "/api/v1/person-bindings"):
            return try json(["viewer_person_id": Self.viewerPersonID, "bindings": []])
        case ("GET", "/api/v1/persons"):
            let people = records("persons", in: fixtures).filter { person in
                guard let groupId = query.integers("group_id").first else { return true }
                return (person["groups"] as? [Object])?.contains { $0["id"] as? Int == groupId } == true
            }
            return try paginated(people, query: query)
        case ("GET", "/api/v1/groups"):
            return try paginated(records("groups", in: fixtures), query: query)
        case ("GET", "/api/v1/gifts"):
            return try paginated(filteredGifts(in: fixtures, query: query), query: query)
        case ("POST", "/api/v1/gifts"):
            return try createGift(from: request.httpBody, fixtures: fixtures)
        case ("GET", "/api/v1/ideas/inbox"):
            let ideas = Array(records("ideas", in: fixtures).prefix(query.limit(default: 10, maximum: 50)))
            return try json(["ideas": ideas, "total": ideas.count])
        case ("GET", "/api/v1/occasions"):
            return try paginated(records("occasions", in: fixtures), query: query)
        case ("GET", "/api/v1/holidays"):
            return try json(records("holidays", in: fixtures))
        case ("GET", "/api/v1/holidays/active-theme"):
            let key: Any = (scenario == .christmas || createdChristmas) ? "christmas" as Any : NSNull()
            return try json(["theme_key": key])
        case ("GET", "/api/v1/activity"):
            let events = records("activity", in: fixtures)
            return try json(["events": Array(events.prefix(query.limit(default: 10, maximum: 50))), "total": events.count])
        default:
            if method == "GET" {
                return try detail(path: path, fixtures: fixtures, query: query)
            }
            return try notFound()
        }
    }

    private typealias Object = [String: Any]

    private func loadFixtures() throws -> Object {
        if let fixtures { return fixtures }
        guard let url = Bundle.module.url(forResource: "hartwell", withExtension: "json"),
              let data = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? Object
        else { throw APIError.invalidPayload }
        fixtures = data
        if scenario != .empty {
            occurrenceRecords.append([
                "id": Self.recipientEventID, "occasion_id": 9001, "name": "Winter Gift Exchange",
                "date": "2026-12-25", "closed": false, "budget_total": "360.00",
                "spent": "79.50", "planned": "96.50", "purchased_count": 3, "unknown_prices": 0,
                "phases": ["considering": 1, "bought": 2, "in_hand": 0, "wrapped": 1, "given": 0],
                "envelopes": [],
            ])
        }
        return data
    }

    private var emptyDashboard: Object {
        ["primary_occasion": NSNull(), "people_needing_gifts": [], "total_ideas": 0, "total_purchased": 0, "my_assignments": 0]
    }

    private var emptyBudget: Object {
        [
            "budget_total": NSNull(), "purchased_amount": "0", "planned_amount": "0", "remaining_amount": NSNull(),
            "purchased_percent": 0, "planned_percent": 0, "remaining_percent": 100, "is_over_budget": false, "has_budget": false
        ]
    }

    private func allRecords(_ key: String, in fixtures: Object) -> [Object] {
        let base = changed[key] ?? (scenario == .empty ? [] : fixtures[key] as? [Object] ?? [])
        return key == "gifts" ? addedGifts + base : base
    }

    private func records(_ key: String, in fixtures: Object) -> [Object] {
        let rows = allRecords(key, in: fixtures)
        return key == "gifts" ? visibleGifts(rows) : rows
    }

    private func giftDiscovery(_ request: URLRequest, fixtures: Object) throws -> HTTPResponse? {
        guard let path = request.url?.path, let method = request.httpMethod else { return nil }
        if path == "/api/v1/gifts/preview", method == "POST" {
            let body = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? Object
            guard let url = body?["url"] as? String else { throw APIError.invalidPayload }
            if url != "https://cloud-cart.example/blocks" {
                return try json(["status": "shop_refused", "url": url, "reason": "shop_refused"])
            }
            return try json([
                "status": "preview", "url": url, "title": "Rainbow building blocks",
                "image_url": "https://cloud-cart.example/blocks-front", "price": "24.99",
                "price_unsure": false, "currency": "USD",
                "store": ["id": 12, "name": "Cloud Cart"]
            ])
        }
        let base = "/api/v1/gifts/lookup"
        if path == base, method == "GET" { return try json(["status": lookupAvailability.rawValue]) }
        guard method == "POST", path.hasPrefix("/api/v1/gifts/"), path.hasSuffix("/lookup") else { return nil }
        if lookupAvailability == .off { return try error(404, code: "FEATURE_OFF", message: "Gift lookup is off") }
        let name: String?
        if path == base {
            let body = try JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? Object
            name = body?["name"] as? String
        } else {
            let id = path.split(separator: "/").dropLast().last.flatMap { Int($0) }
            guard let id, let gift = records("gifts", in: fixtures).first(where: { $0["id"] as? Int == id })
            else { return try notFound() }
            name = gift["name"] as? String
        }
        if lookupAvailability == .premiumRequired { return try json(["status": lookupAvailability.rawValue]) }
        let pictures = ["front", "side", "top"].map { "https://cloud-cart.example/blocks-" + $0 }
        let offers: [Object] = [
            ["store": ["id": 12, "name": "Cloud Cart"], "price": "24.99", "price_unsure": false,
             "currency": "USD", "url": "https://cloud-cart.example/blocks"],
            ["store": "Paper Moon", "price": "26.50", "price_unsure": false,
             "currency": "USD", "url": "https://paper-moon.example/blocks"]
        ]
        let found = name == "Rainbow building blocks"
        return try json(["status": "results", "looked_up_at": ISO8601DateFormatter().string(from: .now),
                         "pictures": found ? pictures : [], "seen_at": found ? offers : []])
    }

    private func visibleGifts(_ gifts: [Object]) -> [Object] {
        gifts.filter { gift in
            gift["status"] as? String == "received" ||
                (gift["person_ids"] as? [Int])?.contains(Self.viewerPersonID) != true
        }
    }

    private func filteredGifts(in fixtures: Object, query: FixtureQuery) -> [Object] {
        let personIds = Set(query.integers("person_ids"))
        let occasionIds = Set(query.integers("occasion_ids"))
        let listIds = Set(query.integers("list_ids"))
        let statuses = Set(query.values("statuses"))
        let search = query.values("search").first
        let gifts = records("gifts", in: fixtures).filter { gift in
            let matchesName = search.map { (gift["name"] as? String)?.localizedCaseInsensitiveContains($0) == true } ?? true
            let matchesPerson = personIds.isEmpty || !personIds.isDisjoint(with: gift["person_ids"] as? [Int] ?? [])
            let matchesStatus = statuses.isEmpty || statuses.contains(gift["status"] as? String ?? "")
            let giftListIds = (gift["list_items"] as? [Object] ?? []).compactMap { $0["list_id"] as? Int }
            return matchesName && matchesPerson && matchesStatus &&
                (occasionIds.isEmpty || !occasionIds.isDisjoint(with: giftListIds)) &&
                (listIds.isEmpty || !listIds.isDisjoint(with: giftListIds))
        }
        switch query.values("sort").first {
        case "price_asc": return gifts.sorted { price($0) < price($1) }
        case "price_desc": return gifts.sorted { price($0) > price($1) }
        default: return gifts
        }
    }

    private func price(_ gift: Object) -> Decimal {
        decimal(gift["price"])
    }

    private func decimal(_ value: Any?) -> Decimal {
        let string = value as? String ?? (value as? NSNumber)?.stringValue
        return string.flatMap { Decimal(string: $0, locale: Locale(identifier: "en_US_POSIX")) } ?? 0
    }

    private func paginated(_ records: [Object], query: FixtureQuery) throws -> HTTPResponse {
        let cursorIndex = query.integers("cursor").first.flatMap { cursor in
            records.firstIndex { $0["id"] as? Int == cursor }
        }
        let remaining = cursorIndex.map { records.suffix(from: $0 + 1) } ?? records[...]
        let page = Array(remaining.prefix(query.limit(default: 50, maximum: 100)))
        let hasMore = page.count < remaining.count
        let cursor = hasMore ? page.last?["id"] as? Int : nil
        return try json(["items": page, "has_more": hasMore, "next_cursor": cursor as Any? ?? NSNull()])
    }

    private func detail(path: String, fixtures: Object, query: FixtureQuery) throws -> HTTPResponse {
        let route = path.split(separator: "/").dropFirst(2)
        let segments = Array(route)
        if segments.count == 2, let id = Int(segments[1]),
           ["persons", "groups", "gifts", "occasions"].contains(segments[0]) {
            let record = records(String(segments[0]), in: fixtures).first { $0["id"] as? Int == id }
            if let record { return try json(record) }
        }
        if segments.count == 4, segments[0] == "budgets", segments[1] == "occasions", segments[3] == "meter",
           let id = Int(segments[2]), records("occasions", in: fixtures).contains(where: { $0["id"] as? Int == id }) {
            let budget = (fixtures["budgets"] as? [String: Object])?[String(id)] ?? emptyBudget
            return try json(budget)
        }
        if segments.count == 3, segments[0] == "persons", segments[2] == "budgets",
           let id = Int(segments[1]), records("persons", in: fixtures).contains(where: { $0["id"] as? Int == id }) {
            return try personBudget(id: id, occasionId: query.integers("occasion_id").first, fixtures: fixtures)
        }
        return try notFound()
    }

    private func personBudget(id: Int, occasionId: Int?, fixtures: Object) throws -> HTTPResponse {
        let gifts = records("gifts", in: fixtures).filter { gift in
            let listIds = (gift["list_items"] as? [Object] ?? []).compactMap { $0["list_id"] as? Int }
            return (gift["person_ids"] as? [Int])?.contains(id) == true &&
                (occasionId.map { listIds.contains($0) } ?? true)
        }
        let purchased = gifts.filter { ["purchased", "received"].contains($0["status"] as? String ?? "") }
        let planned = gifts.filter { ["idea", "selected"].contains($0["status"] as? String ?? "") }
        return try json([
            "person_id": id, "occasion_id": occasionId as Any? ?? NSNull(),
            "gifts_assigned_count": gifts.count, "gifts_assigned_total": total(gifts),
            "gifts_assigned_purchased_count": purchased.count, "gifts_assigned_purchased_total": total(purchased),
            "gifts_purchased_count": 0, "gifts_purchased_total": "0",
            "gifts_to_purchase_count": planned.count, "gifts_to_purchase_total": total(planned)
        ])
    }

    private func total(_ gifts: [Object]) -> String {
        gifts.reduce(Decimal.zero) { result, gift in
            let price = (gift["sale_price"] is String || gift["sale_price"] is NSNumber) ? decimal(gift["sale_price"]) : price(gift)
            return result + price
        }.description
    }

    private func createGift(from data: Data?, fixtures: Object) throws -> HTTPResponse {
        guard let data, let body = try JSONSerialization.jsonObject(with: data) as? Object,
              let name = body["name"] as? String, !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return try error(422, code: "VALIDATION_ERROR", message: "Enter a gift name.")
        }
        let id = (allRecords("gifts", in: fixtures).compactMap { $0["id"] as? Int }.max() ?? 0) + 1
        let timestamp = ISO8601DateFormatter().string(from: .now)
        let personIds = body["person_ids"] as? [Int] ?? []
        var gift: Object = [
            "id": id, "name": name, "url": body["url"] ?? NSNull(), "notes": body["notes"] ?? NSNull(),
            "price": body["price"] ?? NSNull(), "image_url": NSNull(), "source": body["source"] ?? NSNull(), "description": NSNull(),
            "priority": "medium", "status": "idea", "quantity": 1, "sale_price": NSNull(), "purchase_date": NSNull(),
            "additional_urls": [], "extra_data": [:], "from_santa": false, "stores": [], "person_ids": personIds,
            "gift_people": personIds.map { ["person_id": $0, "role": "recipient"] },
            "list_items": [], "created_at": timestamp, "updated_at": timestamp
        ]
        applyGiftFields(body, to: &gift)
        addedGifts.insert(gift, at: 0)
        return try json(gift, status: 201)
    }

    private func catalogRecords(_ kind: CatalogKind) -> [Object] {
        let extra = kind == .store ? ["Apple", "Michaels", "REI", "Cloud Cart"] : ["Playmobil", "Ravensburger"]
        let starters: [Object] = (kind.starterNames + extra).enumerated().map { index, name in
            ["id": index + 1, "name": name]
        }
        return starters + (addedCatalog[kind] ?? [])
    }

    private func catalogResponse(_ request: URLRequest, query: FixtureQuery, fixtures: Object) throws -> HTTPResponse? {
        guard let path = request.url?.path,
              let kind = CatalogKind.allCases.first(where: { path == $0.path || path == $0.path + "/recents" })
        else { return nil }
        let entries = catalogRecords(kind)
        if path.hasSuffix("/recents") {
            let ids = records("gifts", in: fixtures).flatMap { gift in
                switch kind {
                case .store: (gift["stores"] as? [Object] ?? []).compactMap { $0["id"] as? Int }
                case .brand: [gift["brand_id"] as? Int].compactMap { $0 }
                }
            }
            return try json(entries.filter { ids.contains($0["id"] as? Int ?? -1) })
        }
        if request.httpMethod == "GET" { return try paginated(entries, query: query) }
        guard request.httpMethod == "POST", let data = request.httpBody,
              let body = try JSONSerialization.jsonObject(with: data) as? Object,
              let name = body["name"] as? String, !name.isEmpty else { return try notFound() }
        if let entry = entries.first(where: { ($0["name"] as? String)?.localizedCaseInsensitiveCompare(name) == .orderedSame }) {
            return try json(entry, status: 201)
        }
        let entry: Object = ["id": entries.count + 1, "name": name]
        addedCatalog[kind, default: []].append(entry)
        return try json(entry, status: 201)
    }

    private func applyGiftFields(_ body: Object, to gift: inout Object) {
        for field in ["status", "image_url", "brand_id"] {
            if let value = body[field] { gift[field] = value }
        }
        if let brand = body["brand_id"] {
            gift["brand"] = catalogRecords(.brand).first { $0["id"] as? Int == brand as? Int } as Any? ?? NSNull()
        }
        if let ids = body["store_ids"] as? [Int] {
            gift["stores"] = ids.compactMap { id in catalogRecords(.store).first { $0["id"] as? Int == id } }
        }
        if let ids = body["person_ids"] as? [Int] {
            gift["gift_people"] = ids.map { ["person_id": $0, "role": "recipient"] }
        }
        if let occurrence = body["occurrence_id"] as? Int,
           let holiday = occurrenceRecords.first(where: { $0["id"] as? Int == occurrence }) {
            gift["status_holidays"] = [holiday.filter { ["id", "name", "date", "closed"].contains($0.key) }]
            gift["holiday_can_move"] = true
        }
    }

    private func mutation(_ request: URLRequest, fixtures: Object) throws -> HTTPResponse? {
        let path = request.url!.path
        let method = request.httpMethod ?? "GET"
        guard method != "GET" else { return nil }
        if path == "/api/v1/upload/image", method == "POST" { return try json(["image_url": "/fixtures/avatar.jpg"]) }
        let body = (try? JSONSerialization.jsonObject(with: request.httpBody ?? Data()) as? Object) ?? [:]
        let parts = path.split(separator: "/").map(String.init)
        let now = ISO8601DateFormatter().string(from: .now)
        let sampleMatches = "/api/v1/gifting/occurrences/\(Self.recipientEventID)/roll-call/matches"
        if method == "POST", path == sampleMatches {
            guard matchedFixturePerson == nil, body["gift_id"] as? Int == 991,
                  let personID = body["person_id"] as? Int, [901, 902].contains(personID) else {
                return try notFound()
            }
            matchedFixturePerson = personID
            return try json(["placement_id": 992, "undo_token": "fixture-match"], status: 201)
        }
        if method == "POST", path == "\(sampleMatches)/992/undo" {
            guard matchedFixturePerson != nil, body["undo_token"] as? String == "fixture-match" else {
                return try notFound()
            }
            matchedFixturePerson = nil
            return try json(["placement_id": 992])
        }
        if parts.count == 6, parts.prefix(4) == ["api", "v1", "gifting", "occurrences"][...],
           parts[5] == "groups", method == "POST", let eventID = Int(parts[4]),
           let row = occurrenceRecords.first(where: { $0["id"] as? Int == eventID }) {
            return try createFixtureGroup(eventID: eventID, row: row, body: body, fixtures: fixtures)
        }
        if path == "/api/v1/gifting/occurrences", method == "POST" {
            let occasionID = body["occasion_id"] as? Int ?? 0
            let occasion = records("occasions", in: fixtures).first { $0["id"] as? Int == occasionID }
            let row: Object = ["id": occurrenceRecords.count + 1, "occasion_id": occasionID, "name": occasion?["name"] ?? "Family day", "date": body["date"] ?? "2026-12-25", "closed": false, "budget_total": body["budget_total"] ?? NSNull(), "spent": 0, "planned": 0, "purchased_count": 0, "unknown_prices": 0, "phases": ["considering": 0, "bought": 0, "in_hand": 0, "wrapped": 0, "given": 0], "envelopes": []]
            occurrenceRecords.append(row); return try json(row, status: 201)
        }
        if path.hasPrefix("/api/v1/gifting/occurrences/"), method == "PATCH", let id = Int(parts.last ?? ""), let index = occurrenceRecords.firstIndex(where: { $0["id"] as? Int == id }) {
            occurrenceRecords[index].merge(body, uniquingKeysWith: { _, new in new }); return try json(occurrenceRecords[index])
        }
        if path == "/api/v1/holidays", method == "POST" {
            var rows = records("holidays", in: fixtures)
            var row = body
            row["id"] = (rows.compactMap { $0["id"] as? Int }.max() ?? 0) + 1
            row["theme_key"] = NSNull(); row["theme_window_days"] = 45
            row["next_date"] = "2026-12-25"; row["days_until"] = 32
            rows.append(row); changed["holidays"] = rows
            return try json(row, status: 201)
        }
        if parts.count == 3, method == "POST", ["persons", "occasions"].contains(parts[2]) {
            let key = parts[2]
            var rows = records(key, in: fixtures)
            var row: Object = ["id": (rows.compactMap { $0["id"] as? Int }.max() ?? 0) + 1, "created_at": now, "updated_at": now]
            if key == "persons" { row.merge(["groups": [], "occasion_ids": []], uniquingKeysWith: { _, n in n }) }
            else { row.merge(["is_active": true, "person_ids": []], uniquingKeysWith: { _, n in n }) }
            row.merge(body, uniquingKeysWith: { _, n in n })
            if let ids = body["group_ids"] as? [Int] { row["groups"] = records("groups", in: fixtures).filter { ids.contains($0["id"] as? Int ?? -1) } }
            if key == "occasions", let holiday = body["holiday_id"] as? Int, records("holidays", in: fixtures).contains(where: { $0["id"] as? Int == holiday && $0["theme_key"] as? String == "christmas" && ($0["days_until"] as? Int ?? 999) <= ($0["theme_window_days"] as? Int ?? 0) }) { createdChristmas = true }
            rows.insert(row, at: 0); changed[key] = rows; return try json(row, status: 201)
        }
        if parts.count == 4, ["persons", "gifts", "occasions"].contains(parts[2]), let id = Int(parts[3]) {
            guard method == (parts[2] == "gifts" ? "PATCH" : "PUT") else {
                return try error(405, code: "METHOD_NOT_ALLOWED", message: "This fixture does not support that method.")
            }
            let key = parts[2]
            var rows = allRecords(key, in: fixtures)
            if key == "gifts" {
                guard visibleGifts(rows).contains(where: { $0["id"] as? Int == id }) else { return try notFound() }
            }
            guard let index = rows.firstIndex(where: { $0["id"] as? Int == id }) else { return try notFound() }
            rows[index].merge(body, uniquingKeysWith: { _, n in n }); rows[index]["updated_at"] = now
            if let ids = body["group_ids"] as? [Int] { rows[index]["groups"] = records("groups", in: fixtures).filter { ids.contains($0["id"] as? Int ?? -1) } }
            if key == "gifts" {
                applyGiftFields(body, to: &rows[index])
                addedGifts = []
            }
            changed[key] = rows; return try json(rows[index])
        }
        if parts.count == 5, parts[2] == "list-items", method == "PUT", let id = Int(parts[3]) {
            var gifts = allRecords("gifts", in: fixtures)
            for index in gifts.indices {
                var links = gifts[index]["list_items"] as? [Object] ?? []
                if let link = links.firstIndex(where: { $0["id"] as? Int == id }) {
                    links[link]["status"] = body["status"] ?? "selected"; gifts[index]["list_items"] = links
                    addedGifts = []; changed["gifts"] = gifts
                    changed["ideas"] = records("ideas", in: fixtures).filter { $0["id"] as? Int != id }
                    return try json(["id": id, "gift_id": gifts[index]["id"]!, "status": body["status"] ?? "selected"])
                }
            }
            return try notFound()
        }
        return nil
    }

    private func notFound() throws -> HTTPResponse {
        try error(404, code: "NOT_FOUND", message: "No fixture matches this request.")
    }

    private func error(_ status: Int, code: String, message: String) throws -> HTTPResponse {
        try json(["error": ["code": code, "message": message]], status: status)
    }

    private func json(_ value: Any, status: Int = 200) throws -> HTTPResponse {
        HTTPResponse(statusCode: status, body: try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]))
    }
}

private struct FixtureQuery {
    private let items: [URLQueryItem]

    init(_ url: URL) {
        items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []
    }

    func values(_ name: String) -> [String] {
        items.filter { $0.name == name }.compactMap(\.value)
    }

    func integers(_ name: String) -> [Int] {
        values(name).compactMap { Int($0) }
    }

    func limit(default defaultValue: Int, maximum: Int) -> Int {
        min(max(integers("limit").first ?? defaultValue, 1), maximum)
    }
}

extension FixtureTransport {
    private func eventSurface(_ surface: String, row: Object, fixtures: Object) -> Object? {
        let eventID = row["id"] as? Int ?? 0
        let seeded = eventID == Self.recipientEventID
        let people = seeded ? sampleGroupPeople : []
        var result: Object = ["name": row["name"] ?? "Family day", "date": row["date"] ?? "2026-12-25",
                              "closed": row["closed"] ?? false]
        switch surface {
        case "closet":
            result["shelves"] = people.map { $0.filter { ["person_id", "person_name", "photo_url", "is_own", "gifts"].contains($0.key) } }
        case "roll-call":
            result["people"] = people.compactMap { person -> Object? in
                guard let progress = person["progress"] as? Object,
                      let bought = progress["bought"] as? Int,
                      let target = person["count_target"] as? Int else { return nil }
                let ideaCount = (progress["planned_count"] as? Int ?? 0) + (person["person_id"] as? Int == matchedFixturePerson ? 1 : 0)
                return ["person_id": person["person_id"]!, "person_name": person["person_name"]!,
                        "photo_url": person["photo_url"]!, "is_child": target > 1,
                        "bought": bought, "ideas": ideaCount,
                        "remaining": max(0, target - bought), "target": target]
            }
            result["ideas"] = seeded && matchedFixturePerson == nil
                ? [["id": 991, "name": "Paper lantern kit", "price": "14", "image_url": NSNull()]]
                : []
        case "groups", "budgets":
            let candidates = people.map { ["id": $0["person_id"]!, "name": $0["person_name"]!, "photo_url": $0["photo_url"]!] }
            let seededGroups = seeded ? sampleGroupCards(people) : []
            result["budget_total"] = row["budget_total"] ?? NSNull()
            result["total"] = seeded ? fixtureProgress(3, 1, "79.50", "17.00") : fixtureProgress()
            let nullable: Object = [
                "count_target": NSNull(), "money_target": NSNull(), "unit_count_target": NSNull(),
                "unit_money_target": NSNull(), "covered": NSNull(), "eligible": NSNull(), "fairness": NSNull(),
            ]
            result["groups"] = (seededGroups + (groupRecords[eventID] ?? [])).map {
                nullable.merging($0) { _, value in value }
            }
            result["ungrouped"] = []
            result["candidates"] = seeded ? candidates : records("persons", in: fixtures).compactMap { person -> Object? in
                guard let id = person["id"], let name = person["display_name"] else { return nil }
                return ["id": id, "name": name, "photo_url": person["photo_url"] ?? NSNull()]
            }
            result["segments"] = seeded ? [
                ["id": "kids", "name": "Kids", "spent": "62.00", "planned": "17.00"],
                ["id": "neighbors", "name": "Neighbors", "spent": "17.50", "planned": "0"],
            ] : []
        default: return nil
        }
        return result
    }

    private func fixtureProgress(_ bought: Int = 0, _ plannedCount: Int = 0, _ spent: String = "0", _ planned: String = "0") -> Object {
        ["bought": bought, "planned_count": plannedCount, "spent": spent, "planned": planned]
    }

    private var sampleGroupPeople: [Object] {
        func gift(_ id: Int, _ name: String, _ state: String, _ price: String) -> Object {
            var row: Object = ["id": id, "name": name, "state": state, "price": price, "quantity": 1,
                               "url": NSNull(), "image_url": NSNull()]
            if id == 912 { row["brand"] = catalogRecords(.brand).first { $0["name"] as? String == "Crayola" } }
            return row
        }
        return [
            ["person_id": 901, "person_name": "Avery", "photo_url": StickerImage(icon: .fox, tint: .pink).dataURI,
             "is_own": false, "progress": fixtureProgress(2, 1, "62.00", "17.00"),
             "count_target": 4, "money_target": "90", "covered": false,
             "gifts": [gift(911, "Solar robot", "wrapped", "42"), gift(912, "Kite kit", "bought", "20"),
                       gift(913, "Block printing set", "idea", "17")]],
            ["person_id": 902, "person_name": "Parker", "photo_url": StickerImage(icon: .dinosaur, tint: .mint).dataURI,
             "is_own": false, "progress": fixtureProgress(), "count_target": 4, "money_target": "90",
             "covered": false, "gifts": []],
            ["person_id": 903, "person_name": "Morgan", "photo_url": NSNull(), "is_own": true,
             "progress": NSNull(), "count_target": NSNull(), "money_target": NSNull(), "covered": NSNull(), "gifts": []],
            ["person_id": 904, "person_name": "Harper", "photo_url": NSNull(), "is_own": false,
             "progress": fixtureProgress(1, 0, "17.50"), "count_target": 1, "money_target": NSNull(),
             "covered": true, "gifts": [gift(914, "Herb drying rack", "bought", "17.50")]],
        ]
    }

    private func sampleGroupCards(_ people: [Object]) -> [Object] {
        [
            ["id": "kids", "name": "Kids", "shape": "per_person", "is_kids": true, "people": Array(people.prefix(2)),
             "progress": fixtureProgress(2, 1, "62.00", "17.00"), "count_target": 8, "money_target": "180",
             "unit_count_target": 4, "unit_money_target": "90", "covered": 0, "eligible": 2,
             "fairness": ["ahead": "Avery", "behind": "Parker", "count": 2, "money": "62"]],
            ["id": "neighbors", "name": "Neighbors", "shape": "per_person", "is_kids": false, "people": Array(people.suffix(2)),
             "progress": fixtureProgress(1, 0, "17.50"), "covered": 1, "eligible": 1],
            ["id": "studio", "name": "Studio", "shape": "shared_pot", "is_kids": false,
             "people": [], "progress": fixtureProgress(), "money_target": "60", "unit_money_target": "60"],
            ["id": "swap", "name": "Book swap", "shape": "exchange", "is_kids": false,
             "people": [], "progress": fixtureProgress(), "count_target": 1, "money_target": "25", "unit_money_target": "25"],
        ]
    }

    private func createFixtureGroup(eventID: Int, row: Object, body: Object, fixtures: Object) throws -> HTTPResponse {
        guard row["closed"] as? Bool != true,
              let name = body["name"] as? String,
              let shape = body["shape"] as? String,
              let members = body["member_ids"] as? [Int],
              let view = eventSurface("groups", row: row, fixtures: fixtures) else { return try notFound() }
        let existing = view["groups"] as? [Object] ?? []
        if existing.contains(where: { ($0["name"] as? String)?.caseInsensitiveCompare(name) == .orderedSame }) {
            return try error(409, code: "CONFLICT", message: "This group name is already used in the event")
        }
        let candidates = view["candidates"] as? [Object] ?? []
        let selected = candidates.filter { members.contains($0["id"] as? Int ?? 0) }
        let people = selected.map { candidate -> Object in
            if let person = sampleGroupPeople.first(where: { $0["person_id"] as? Int == candidate["id"] as? Int }) {
                return person
            }
            return ["person_id": candidate["id"]!, "person_name": candidate["name"]!,
                    "photo_url": candidate["photo_url"]!, "is_own": false, "gifts": [],
                    "progress": fixtureProgress(), "covered": false, "count_target": NSNull(), "money_target": NSNull()]
        }
        let visible = people.filter { $0["is_own"] as? Bool != true }
        let records = visible.compactMap { $0["progress"] as? Object }
        let total = records.reduce(into: (bought: 0, count: 0, spent: Decimal(0), planned: Decimal(0))) { sum, progress in
            sum.bought += progress["bought"] as? Int ?? 0
            sum.count += progress["planned_count"] as? Int ?? 0
            sum.spent += Decimal(string: progress["spent"] as? String ?? "0") ?? 0
            sum.planned += Decimal(string: progress["planned"] as? String ?? "0") ?? 0
        }
        let ownOnly = !people.isEmpty && visible.isEmpty
        let target = (body["money_target"] as? NSNumber)?.decimalValue
        let envelopeTarget = shape == "per_person" ? target.map { $0 * Decimal(visible.count) } : target
        let group: Object = [
            "id": "added-\(existing.count + 1)", "name": name, "shape": shape,
            "is_kids": name.lowercased() == "kids" && shape == "per_person", "people": people,
            "progress": ownOnly ? NSNull() as Any : fixtureProgress(total.bought, total.count, "\(total.spent)", "\(total.planned)"),
            "unit_money_target": ownOnly ? NSNull() : body["money_target"] ?? NSNull(),
            "unit_count_target": ownOnly ? NSNull() : body["count_target"] ?? NSNull(),
            "count_target": ownOnly ? NSNull() : body["count_target"] ?? NSNull(),
            "money_target": (ownOnly ? nil : envelopeTarget).map { "\($0)" } as Any? ?? NSNull(),
            "covered": !ownOnly && shape == "per_person" ? visible.filter { $0["covered"] as? Bool == true }.count as Any : NSNull(),
            "eligible": !ownOnly && shape == "per_person" ? visible.count as Any : NSNull(),
        ]
        groupRecords[eventID, default: []].append(group)
        return try json(eventSurface("groups", row: row, fixtures: fixtures) ?? [:], status: 201)
    }
}
