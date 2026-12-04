import XCTest
import FamilyGiftingKit
@testable import FamilyGifting

final class GiftSheetTests: XCTestCase {
    func testCanSaveAnIdeaFromStepOneWithOnlyAName() {
        var draft = GiftSheetDraft()
        XCTAssertEqual(draft.step, .recipient)
        XCTAssertFalse(draft.canSave)
        draft.skip()
        XCTAssertEqual(draft.step, .recipient)
        draft.name = "Paper kite"
        XCTAssertTrue(draft.canSave)
        XCTAssertEqual(draft.status, .idea)
        XCTAssertNil(draft.normalizedLink)
    }

    func testSkipAndBackKeepAnswers() {
        var draft = GiftSheetDraft()
        draft.name = "Paper kite"
        draft.personIds = [5]
        draft.next()
        draft.stores = [CatalogEntry(id: 2, name: "Target")]
        draft.skip()
        XCTAssertEqual(draft.step, .brand)
        draft.skip()
        XCTAssertEqual(draft.step, .price)
        draft.price = "12"
        draft.skip()
        XCTAssertEqual(draft.step, .picture)
        draft.back()
        XCTAssertEqual(draft.price, "12")
        draft.back()
        draft.back()
        XCTAssertEqual(draft.stores.map(\.name), ["Target"])
        draft.back()
        XCTAssertEqual(draft.personIds, [5])
        XCTAssertEqual(draft.name, "Paper kite")
    }

    func testFiveEditRowsDescribeTheCurrentAnswers() {
        var draft = GiftSheetDraft()
        draft.name = "Light-up tracing pad"
        draft.stores = [CatalogEntry(id: 2, name: "Target")]
        draft.brand = CatalogEntry(id: 1, name: "Crayola")
        draft.status = .purchased
        let steps = GiftStep.allCases
        XCTAssertEqual(steps.map(\.rowTitle), ["Name and who", "Store", "Brand", "Price and status", "Picture"])
        XCTAssertEqual(steps.map { draft.summary(for: $0, recipients: ["Wren"], holidays: []) },
                       ["Light-up tracing pad · Wren", "Target", "Crayola", "Bought", "Brand picture"])
    }

    func testLinkRefusalKeepsTypedLinkAndManualFields() throws {
        let link = "https://cloud-cart.example/refused"
        let payload = Data("""
        {"status":"shop_refused","url":"\(link)","reason":"shop_refused"}
        """.utf8)
        let preview = try JSONDecoder().decode(GiftLinkPreview.self, from: payload)
        var draft = GiftSheetDraft()
        draft.url = link
        draft.name = "Rainbow blocks"
        XCTAssertEqual(GiftLinkReview(preview), .refused)
        draft.confirmLink(preview)
        XCTAssertEqual(draft.name, "Rainbow blocks")
        XCTAssertEqual(draft.normalizedLink, link)
        XCTAssertNil(draft.imageUrl)
        XCTAssertTrue(draft.canSave)
    }

    func testLinkAndLookupChoicesOnlyChangeDraftWhenApplied() {
        let link = "https://cloud-cart.example/blocks"
        let preview = GiftLinkPreview(url: link, title: "Rainbow blocks", imageUrl: link + ".png",
                                      price: 24, currency: "USD")
        var draft = GiftSheetDraft()
        draft.url = link
        XCTAssertEqual(GiftLinkReview(preview), .offered)
        XCTAssertEqual(draft.name, "")
        XCTAssertNil(draft.imageUrl)
        XCTAssertEqual(draft.price, "")
        draft.confirmLink(preview)
        XCTAssertEqual(draft.name, "Rainbow blocks")
        XCTAssertEqual(draft.imageUrl, link + ".png")
        XCTAssertEqual(draft.price, "24")

        let store = CatalogEntry(id: 12, name: "Cloud Cart")
        draft.pickPicture(link + "-side.png")
        draft.pickOffer(price: 26, store: store)
        draft.pickOffer(price: 27, store: store)
        XCTAssertEqual(draft.imageUrl, link + "-side.png")
        XCTAssertEqual(draft.price, "27")
        XCTAssertEqual(draft.stores, [store])
    }

    func testUnsureOrNonUSDPricesAreNotApplied() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let payload = Data("""
        {"status":"preview","url":"https://cloud-cart.example/blocks","price":"24.99","price_unsure":true,"currency":"USD"}
        """.utf8)
        let preview = try decoder.decode(GiftLinkPreview.self, from: payload)
        var draft = GiftSheetDraft()
        draft.confirmLink(preview)
        XCTAssertEqual(draft.price, "")
        XCTAssertTrue(pulledPrice(try XCTUnwrap(preview.price), currency: "USD", unsure: true).contains("Unsure"))
        XCTAssertNil(usablePulledPrice(24, currency: "EUR", unsure: false))
    }

    func testLookupEntryVisibility() {
        XCTAssertEqual(GiftLookupEntry(availability: nil, visible: true), .hidden)
        XCTAssertEqual(GiftLookupEntry(availability: .off, visible: true), .hidden)
        XCTAssertEqual(GiftLookupEntry(availability: .premiumRequired, visible: true), .premium)
        XCTAssertEqual(GiftLookupEntry(availability: .available, visible: true), .search)
        for status in [GiftLookupAvailability.off, .premiumRequired, .available] {
            XCTAssertEqual(GiftLookupEntry(availability: status, visible: false), .hidden)
        }
    }

    func testLongestBrandGuessAndExplicitNoBrand() {
        var draft = GiftSheetDraft()
        draft.name = "junior kite kit"
        let directory = [CatalogEntry(id: 1, name: "Kite"), CatalogEntry(id: 2, name: "Junior Kite")]
        XCTAssertEqual(draft.resolvedBrand(in: directory)?.id, 2)
        draft.automaticBrand = false
        XCTAssertNil(draft.resolvedBrand(in: directory))
    }
}
