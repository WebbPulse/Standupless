import XCTest

/// Opens the app's screens on sample data and keeps a picture of each.
///
/// The pictures are for people to look at. A test fails only when a screen cannot be reached or
/// loses its place.
@MainActor
final class ScreenshotTests: XCTestCase {
    /// The app on sample data.
    private let app = XCUIApplication()

    /// Whether the device is an iPad, which also gets landscape pictures.
    private var isPad: Bool {
        UIDevice.current.userInterfaceIdiom == .pad
    }

    /// Takes pictures of every screen with the device upright.
    func testPortrait() {
        captureScreens(in: .portrait)
    }

    /// Takes pictures of every screen with the iPad on its side.
    func testLandscape() throws {
        try XCTSkipUnless(isPad, "The app is portrait only on iPhone")
        captureScreens(in: .landscapeLeft)
    }

    /// Turns the iPad there and back with a screen open, which must stay open.
    func testRotation() throws {
        try XCTSkipUnless(isPad, "The app is portrait only on iPhone")
        launch(in: .portrait)
        open("Projects")
        capture("rotation-1-before", showing: app.navigationBars["Projects"])
        rotate(to: .landscapeLeft)
        capture("rotation-2-landscape", showing: app.navigationBars["Projects"])
        rotate(to: .portrait)
        capture("rotation-3-back", showing: app.navigationBars["Projects"])
    }

    /// Takes pictures of every screen, each in a fresh launch.
    ///
    /// - Parameter orientation: How the device is held.
    private func captureScreens(in orientation: UIDeviceOrientation) {
        let suffix = orientation.isLandscape ? "landscape" : "portrait"
        launch(in: orientation, isSignedIn: false)
        capture("\(suffix)-sign-in", showing: app.staticTexts["Standupless"])

        launch(in: orientation)
        if isPad {
            capture("\(suffix)-start", showing: app.navigationBars["My issues"])
        }
        showSidebar()
        capture("\(suffix)-sidebar", showing: row("Operations"))
        if !isPad {
            app.swipeUp()
            capture("\(suffix)-sidebar-end", showing: row("Settings"))
            app.swipeDown()
        }
        app.buttons["Workspaces and account"].firstMatch.tap()
        capture("\(suffix)-workspaces", showing: app.buttons["Sign out"])

        for (name, title) in [("projects", "Projects"), ("team", "Engineering")] {
            launch(in: orientation)
            open(title)
            capture("\(suffix)-\(name)", showing: app.navigationBars[title])
        }
    }

    /// Starts the app afresh.
    ///
    /// - Parameters:
    ///   - orientation: How the device is held.
    ///   - isSignedIn: Whether somebody is signed in.
    private func launch(in orientation: UIDeviceOrientation, isSignedIn: Bool = true) {
        app.launchEnvironment = isSignedIn ? [:] : ["SCREENSHOT_SIGNED_OUT": "1"]
        app.launch()
        rotate(to: orientation)
    }

    /// Turns the device and waits for the app to follow.
    ///
    /// - Parameter orientation: How to hold the device.
    private func rotate(to orientation: UIDeviceOrientation) {
        XCUIDevice.shared.orientation = orientation
        let turned = expectation(
            for: NSPredicate { [app] _, _ in
                MainActor.assumeIsolated {
                    let size = app.windows.firstMatch.frame.size
                    return orientation.isLandscape == (size.width > size.height)
                }
            },
            evaluatedWith: nil
        )
        wait(for: [turned], timeout: 20)
    }

    /// Opens a sidebar row.
    ///
    /// - Parameter title: The row's title.
    private func open(_ title: String) {
        showSidebar()
        row(title).tap()
    }

    /// Brings the sidebar on screen where the app has hidden it.
    private func showSidebar() {
        let first = row("My issues")
        if !first.waitForExistence(timeout: 10) || !first.isHittable {
            app.buttons["ToggleSidebar"].firstMatch.tap()
        }
        XCTAssertTrue(row("Operations").waitForExistence(timeout: 20), "The teams did not load")
    }

    /// Finds a list row.
    ///
    /// - Parameter title: The row's title.
    /// - Returns: The row's text.
    private func row(_ title: String) -> XCUIElement {
        app.cells.staticTexts[title].firstMatch
    }

    /// Waits for a screen and keeps a picture of it, also when the screen never came.
    ///
    /// - Parameters:
    ///   - name: The picture's name, without the device.
    ///   - element: What shows that the screen is there.
    private func capture(_ name: String, showing element: XCUIElement) {
        let isShown = element.waitForExistence(timeout: 20)
        let settled = expectation(description: "Animations have ended")
        settled.isInverted = true
        wait(for: [settled], timeout: 1)
        let picture = XCTAttachment(image: uprightScreen(), quality: .original)
        picture.name = "\(isPad ? "ipad" : "iphone")-\(name)"
        picture.lifetime = .keepAlways
        add(picture)
        XCTAssertTrue(isShown, "\(name) did not appear:\n\(app.debugDescription)")
    }

    /// Takes a picture of the screen with its pixels the right way up.
    ///
    /// A screenshot of a turned iPad is stored sideways with a note to turn it, which some viewers
    /// ignore.
    ///
    /// - Returns: The picture, which needs no turning.
    private func uprightScreen() -> UIImage {
        let screen = XCUIScreen.main.screenshot().image
        let format = UIGraphicsImageRendererFormat()
        format.scale = screen.scale
        format.opaque = true
        return UIGraphicsImageRenderer(size: screen.size, format: format).image { _ in
            screen.draw(at: .zero)
        }
    }
}
