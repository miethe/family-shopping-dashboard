import Foundation

/// Safari product data awaiting confirmation in the app's gift sheet.
public struct SharedProduct: Codable, Equatable, Sendable {
    public let title: String?
    public let imageURL: String?
    public let price: Decimal?
    public let currency: String?

    public init?(safariFields: [String: String]) {
        let title = safariFields["title"]?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.title = title.flatMap { $0.isEmpty ? nil : String($0.prefix(255)) }
        imageURL = safariFields["image"].flatMap(SharedIdeaDraft.webURL)?.absoluteString
        price = safariFields["price"].flatMap {
            guard $0.wholeMatch(of: /[0-9]{1,12}(?:\.[0-9]{1,6})?/) != nil else { return nil }
            return Decimal(string: $0, locale: Locale(identifier: "en_US_POSIX"))
        }
        currency = safariFields["currency"].flatMap {
            $0.wholeMatch(of: /[A-Z]{3}/) != nil ? $0 : nil
        }
        guard self.title != nil || imageURL != nil || price != nil else { return nil }
    }
}

public struct SharedGiftLink: Codable, Equatable, Identifiable, Sendable {
    public let id: UUID
    let account: String
    public let url: String
    public let notes: String?
    public let product: SharedProduct?
}
