// swift-tools-version: 6.2

import PackageDescription

let package = Package(
    name: "StanduplessKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "StanduplessKit", targets: ["StanduplessKit"])
    ],
    dependencies: [
        .package(path: "../StanduplessAPI")
    ],
    targets: [
        .target(
            name: "StanduplessKit",
            dependencies: ["StanduplessAPI"],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "StanduplessKitTests",
            dependencies: ["StanduplessKit"],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
    ]
)
