import XCTest

/// Deliberately failing test.
final class PlantedFailureTests: XCTestCase {
  /// Always fails.
  func testPlantedFailure() {
    XCTFail("planted failure")
  }
}
