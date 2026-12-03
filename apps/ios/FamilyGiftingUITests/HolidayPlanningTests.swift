import XCTest

final class HolidayPlanningTests: XCTestCase {
    @MainActor
    func testIdeaCanBeDraggedOrMatchedByTap() {
        let app = XCUIApplication()
        app.launchArguments = ["--fixture", "christmas", "--screen", "who"]
        app.launch()

        let idea = app.buttons["Match Paper lantern kit"]
        XCTAssertTrue(idea.waitForExistence(timeout: 8))
        let target = app.descendants(matching: .any)
            .matching(NSPredicate(format: "label BEGINSWITH %@", "Parker"))
            .firstMatch
        XCTAssertTrue(target.exists)
        idea.press(forDuration: 0.7, thenDragTo: target)
        let receipt = app.staticTexts["Paper lantern kit matched to Parker."]
        XCTAssertTrue(receipt.waitForExistence(timeout: 5))

        app.buttons["Undo"].tap()
        XCTAssertTrue(idea.waitForExistence(timeout: 5))
        idea.tap()
        XCTAssertTrue(app.staticTexts["Who is it for?"].waitForExistence(timeout: 5))

        let fallback = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        fallback.name = "Who-matching-fallback"
        fallback.lifetime = .keepAlways
        add(fallback)

        app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Parker")).firstMatch.tap()
        XCTAssertTrue(receipt.waitForExistence(timeout: 5))
    }
}
