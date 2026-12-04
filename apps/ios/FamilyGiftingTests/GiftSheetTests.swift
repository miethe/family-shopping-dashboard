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

    func testLongestBrandGuessAndExplicitNoBrand() {
        var draft = GiftSheetDraft()
        draft.name = "junior kite kit"
        let directory = [CatalogEntry(id: 1, name: "Kite"), CatalogEntry(id: 2, name: "Junior Kite")]
        XCTAssertEqual(draft.resolvedBrand(in: directory)?.id, 2)
        draft.automaticBrand = false
        XCTAssertNil(draft.resolvedBrand(in: directory))
    }
}
