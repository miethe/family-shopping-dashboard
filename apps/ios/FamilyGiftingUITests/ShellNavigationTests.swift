import XCTest

final class ShellNavigationTests: XCTestCase {
    @MainActor
    func testChatAndWebPlannerPresentFromNativeShell() {
        let app = XCUIApplication()
        app.launchArguments = ["--fixture", "sample"]
        app.launch()

        let chat = app.buttons["Chat"]
        XCTAssertTrue(chat.waitForExistence(timeout: 8))
        chat.tap()
        let chatSheet = app.navigationBars["Chat"]
        XCTAssertTrue(chatSheet.waitForExistence(timeout: 5))
        chatSheet.buttons["Done"].tap()

        let more = app.tabBars.buttons["More"]
        XCTAssertTrue(more.waitForExistence(timeout: 5))
        more.tap()
        let planner = app.buttons["Web Planner"]
        XCTAssertTrue(planner.waitForExistence(timeout: 5))
        planner.tap()
        let plannerSheet = app.navigationBars["Web Planner"]
        XCTAssertTrue(plannerSheet.waitForExistence(timeout: 5))
        plannerSheet.buttons["Done"].tap()
        XCTAssertTrue(planner.waitForExistence(timeout: 5))
    }
}
