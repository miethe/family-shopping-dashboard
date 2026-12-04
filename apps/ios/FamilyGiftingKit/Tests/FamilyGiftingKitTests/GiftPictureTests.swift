import Foundation
import Testing
@testable import FamilyGiftingKit

struct GiftPictureTests {
    @Test func photoTakesPrecedenceInEveryState() {
        for state in ClosetState.allCases {
            #expect(GiftPictureKind.choose(hasPhoto: true, state: state, hasBrand: true) == .photo)
        }
    }

    @Test func ideaAndParcelTakePrecedenceOverBrand() {
        #expect(GiftPictureKind.choose(hasPhoto: false, state: .idea, hasBrand: true) == .idea)
        #expect(GiftPictureKind.choose(hasPhoto: false, state: .wrapped, hasBrand: true) == .parcel)
        #expect(GiftPictureKind.choose(hasPhoto: false, state: .given, hasBrand: true) == .parcel)
    }

    @Test func brandStandInIsForToBuyAndBought() {
        for state in [ClosetState.toBuy, .bought] {
            #expect(GiftPictureKind.choose(hasPhoto: false, state: state, hasBrand: true) == .brand)
            #expect(GiftPictureKind.choose(hasPhoto: false, state: state, hasBrand: false) == .plain)
        }
    }

    @Test func updateDistinguishesClearingAndLeavingFieldsAlone() throws {
        var patch = GiftUpdate(price: 12)
        patch.clearing = [.imageUrl, .brandId]
        let json = try #require(JSONSerialization.jsonObject(with: WireFormat.encoder().encode(patch)) as? [String: Any])
        #expect(json["image_url"] is NSNull)
        #expect(json["brand_id"] is NSNull)
        #expect(json["price"] as? Int == 12)
        #expect(json["person_ids"] == nil)
    }
}

struct NativeGiftVisibilityTests {
    @Test func recipientCannotReadTheirSurpriseOrItsCatalogRecency() async throws {
        let client = APIClient(address: .fixture, transport: FixtureTransport(scenario: .sample), tokenStore: MemoryTokenStore())
        _ = try await client.login(email: "sam@hartwell.example", password: "fixture-password")
        let viewer = try #require(try await client.viewerPersonBinding().viewerPersonId)
        let brand = try await client.createCatalogEntry(.brand, name: "Example Maker")
        let store = try await client.createCatalogEntry(.store, name: "Maple Street Toys")
        let receipt = try await client.createGift(GiftCreate(name: "Surprise for Sam", personIds: [viewer],
                                                            status: .selected, storeIds: [store.id], brandId: brand.id))
        #expect(try await client.gifts(search: receipt.name).items.isEmpty)
        await #expect(throws: APIError.self) { try await client.gift(id: receipt.id) }
        #expect(try await client.catalogRecents(.brand).contains(brand) == false)
        #expect(try await client.catalogRecents(.store).contains(store) == false)
    }

    @Test func markPathMustBeServerRelative() async throws {
        let transport = MarkTransport()
        let client = APIClient(address: .fixture, transport: transport, tokenStore: MemoryTokenStore())
        let ref = String(repeating: "a", count: 64) + ".png"
        await #expect(throws: APIError.invalidPayload) {
            try await client.catalogMarkData(at: "https://other.example/catalog-marks/" + ref)
        }
        #expect(await transport.request == nil)
        _ = try await client.catalogMarkData(at: "/catalog-marks/" + ref)
        let request = try #require(await transport.request)
        #expect(request.url?.host == "hartwell.example.invalid")
        #expect(request.url?.path == "/api/v1/catalog-marks/" + ref)
        #expect(request.value(forHTTPHeaderField: "Authorization") == nil)
    }
}

private actor MarkTransport: HTTPTransport {
    var request: URLRequest?

    func send(_ request: URLRequest) async throws -> HTTPResponse {
        self.request = request
        return HTTPResponse(statusCode: 200, body: Data())
    }
}
