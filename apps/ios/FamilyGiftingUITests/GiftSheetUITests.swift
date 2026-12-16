import XCTest
import UIKit

final class GiftSheetUITests: XCTestCase {
    @MainActor
    func testAddGiftThroughSavedThenEdit() {
        let app = launchGifts()
        app.buttons["Add gift"].tap()
        XCTAssertTrue(app.staticTexts["1 of 5"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Wren Hartwell"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Sam Hartwell"].exists)
        capture("step1-no-link")

        let name = app.textFields["gift-name"]
        name.tap()
        name.typeText("Crayola light-up tracing pad")
        app.buttons["Wren Hartwell"].tap()
        app.buttons["Next"].tap()

        let target = app.buttons["Target"]
        XCTAssertTrue(target.waitForExistence(timeout: 5))
        target.tap()
        capture("build1-store")
        app.buttons["More stores"].tap()
        XCTAssertTrue(app.staticTexts["A to Z"].exists)
        capture("build1-store-more")
        app.buttons["Back to stores"].tap()
        app.buttons["Next"].tap()

        XCTAssertTrue(app.buttons["Crayola, from the name"].waitForExistence(timeout: 5))
        capture("build1-brand")
        app.buttons["Skip"].tap()
        XCTAssertTrue(app.staticTexts["4 of 5"].exists)
        app.buttons["Bought"].tap()
        app.buttons["gift-holiday"].tap()
        app.buttons.containing(NSPredicate(format: "label CONTAINS %@", "Winter Gift Exchange")).firstMatch.tap()
        app.buttons["Next"].tap()
        XCTAssertTrue(app.buttons["Choose a photo"].exists)
        XCTAssertTrue(app.buttons["Take a photo"].exists)
        XCTAssertFalse(app.buttons["Find pictures"].exists)
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved"].waitForExistence(timeout: 8))
        XCTAssertTrue(app.staticTexts["Crayola light-up tracing pad"].exists)
        capture("build2-saved")
        app.buttons["Done"].tap()

        let gift = app.buttons.containing(NSPredicate(format: "label CONTAINS %@", "Crayola light-up tracing pad")).firstMatch
        XCTAssertTrue(gift.waitForExistence(timeout: 5))
        gift.tap()
        XCTAssertTrue(app.buttons["Edit gift"].waitForExistence(timeout: 5))
        let store = app.descendants(matching: .any)["gift-detail-from"]
        let brand = app.descendants(matching: .any)["gift-detail-brand"]
        XCTAssertTrue(store.exists)
        XCTAssertEqual(store.value as? String, "Target")
        XCTAssertTrue(brand.exists)
        XCTAssertEqual(brand.value as? String, "Crayola")
        capture("build3-gift-marks-off")
        app.buttons["Edit gift"].tap()
        XCTAssertTrue(app.staticTexts["Edit"].waitForExistence(timeout: 5))
        capture("build2-edit")
        for (step, heading) in [
            ("recipient", "What is it, and who is it for?"),
            ("store", "Where is it from?"),
            ("brand", "What brand?"),
            ("price", "Price and where it stands"),
            ("picture", "Picture")
        ] {
            app.buttons["gift-edit-\(step)"].tap()
            XCTAssertTrue(app.staticTexts[heading].waitForExistence(timeout: 5))
            app.buttons["Cancel"].tap()
        }
        XCTAssertTrue(app.buttons["More details"].exists)
    }

    @MainActor
    func testSaveFromFirstStepAndAddAnother() {
        let app = launchGifts()
        app.buttons["Add gift"].tap()
        let name = app.textFields["gift-name"]
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Save idea"].isEnabled)
        name.tap()
        name.typeText("Paper kite")
        app.buttons["Save idea"].tap()
        XCTAssertTrue(app.staticTexts["Saved"].waitForExistence(timeout: 8))
        app.buttons["Add another"].tap()
        XCTAssertTrue(app.staticTexts["1 of 5"].exists)
        XCTAssertFalse(app.buttons["Save idea"].isEnabled)
    }

    @MainActor
    func testClosetShowsFixtureShelf() {
        let app = XCUIApplication()
        app.launchArguments = ["--fixture", "christmas", "--screen", "closet"]
        app.launch()
        XCTAssertTrue(app.staticTexts["Present Closet"].waitForExistence(timeout: 8))
        XCTAssertTrue(app.staticTexts["Kite kit"].exists)
        capture("build3-closet")
    }

    @MainActor
    func testPasteLinkReviewThenPickLookupResults() {
        let app = launchGifts(lookup: "available")
        app.buttons["Add gift"].tap()
        guard pasteLink("https://cloud-cart.example/blocks", into: app) else { return }
        let confirm = app.buttons["Looks right"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 8))
        XCTAssertFalse(app.buttons["Save idea"].isEnabled)
        let fix = app.buttons["Fix something"]
        let footer = app.otherElements["gift-footer"]
        XCTAssertTrue(footer.exists)
        XCTAssertTrue(fix.waitForExistence(timeout: 5))
        XCTAssertTrue(confirm.isHittable)
        XCTAssertTrue(fix.isHittable)
        XCTAssertLessThanOrEqual(confirm.frame.maxY, footer.frame.minY)
        XCTAssertLessThanOrEqual(fix.frame.maxY, footer.frame.minY)
        capture("U1-after")
        confirm.tap()
        XCTAssertEqual(app.textFields["gift-name"].value as? String, "Rainbow building blocks")
        app.buttons["Next"].tap()
        app.buttons["Skip"].tap()
        app.buttons["Skip"].tap()
        app.buttons["Next"].tap()
        let lookup = app.buttons["gift-lookup"]
        if !lookup.isHittable { app.swipeUp() }
        XCTAssertTrue(lookup.waitForExistence(timeout: 5))
        lookup.tap()
        let picture = app.buttons["Use picture 2"]
        XCTAssertTrue(picture.waitForExistence(timeout: 10))
        let offer = app.buttons.matching(identifier: "lookup-use-offer").firstMatch
        XCTAssertTrue(offer.exists)
        XCTAssertFalse(app.buttons["Price and store applied"].exists)
        picture.tap()
        capture("K1-lookup-results")
        offer.tap()
        XCTAssertTrue(app.buttons.containing(NSPredicate(format: "label CONTAINS %@", "Price and store applied")).firstMatch.waitForExistence(timeout: 5))
        app.buttons["Close lookup"].tap()
        XCTAssertTrue(app.staticTexts["Picture"].waitForExistence(timeout: 5))
    }

    @MainActor
    func testRefusalKeepsLinkAndAllowsManualEntry() {
        let app = launchGifts()
        app.buttons["Add gift"].tap()
        let link = "https://cloud-cart.example/refused"
        guard pasteLink(link, into: app) else { return }
        let refusal = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "That shop would not share details. We kept the link.")).firstMatch
        XCTAssertTrue(refusal.waitForExistence(timeout: 8))
        XCTAssertEqual(app.textFields["gift-link"].value as? String, link)
        capture("U2-link-refused")
        let name = app.textFields["gift-name"]
        name.tap()
        name.typeText("Paper kite")
        XCTAssertTrue(app.buttons["Save idea"].isEnabled)
        app.buttons["Save idea"].tap()
        XCTAssertTrue(app.staticTexts["Saved"].waitForExistence(timeout: 8))
        XCTAssertFalse(app.buttons["gift-lookup"].exists)
    }

    @MainActor
    func testPremiumLookupShowsExplainerWithoutResults() {
        let app = launchGifts(lookup: "premium_required")
        app.buttons["Add gift"].tap()
        let name = app.textFields["gift-name"]
        name.tap()
        name.typeText("Rainbow building blocks")
        app.buttons["Save idea"].tap()
        let lookup = app.buttons["gift-lookup"]
        XCTAssertTrue(lookup.waitForExistence(timeout: 8))
        XCTAssertTrue(lookup.label.contains("Premium"))
        lookup.tap()
        XCTAssertTrue(app.buttons["Not now"].waitForExistence(timeout: 8))
        XCTAssertFalse(app.staticTexts["Seen at"].exists)
        XCTAssertFalse(app.buttons["Use picture 1"].exists)
        capture("K-premium")
    }

    @MainActor
    private func pasteLink(_ url: String, into app: XCUIApplication) -> Bool {
        let field = app.textFields["gift-link"]
        guard field.waitForExistence(timeout: 5) else {
            XCTFail("Gift link field did not appear")
            return false
        }
        let paste = app.descendants(matching: .any).matching(NSPredicate(format: "label == %@", "Paste")).firstMatch
        let allow = app.alerts.buttons["Allow Paste"]
        let pasteResult = NSPredicate { _, _ in field.value as? String == url || allow.exists }

        for _ in 0..<2 {
            field.tap()
            UIPasteboard.general.string = url
            field.press(forDuration: 1.2)
            if paste.waitForExistence(timeout: 4) { paste.tap() }
            else { field.typeKey("v", modifierFlags: .command) }

            _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: pasteResult, object: nil)], timeout: 3)
            if allow.exists {
                allow.tap()
                let pasted = NSPredicate(format: "value == %@", url)
                _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: pasted, object: field)], timeout: 3)
            }

            let value = field.value as? String
            if value == url {
                field.typeText("\n")
                return true
            }
            guard value == field.placeholderValue || value == "" else { break }
        }

        XCTFail("Pasting \(url) into the gift link field left \(String(describing: field.value))")
        return false
    }

    @MainActor
    private func launchGifts(lookup: String = "off") -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["--fixture", "sample", "--screen", "gifts", "--fixture-lookup", lookup]
        app.launch()
        XCTAssertTrue(app.buttons["Add gift"].waitForExistence(timeout: 8))
        return app
    }

    @MainActor
    private func capture(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}
