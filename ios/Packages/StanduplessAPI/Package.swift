// swift-tools-version: 6.2

import PackageDescription

let package = Package(
    name: "StanduplessAPI",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "StanduplessAPI", targets: ["StanduplessAPI"])
    ],
    targets: [
        .target(
            name: "StanduplessAPI",
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "StanduplessAPITests",
            dependencies: ["StanduplessAPI"],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
    ]
)
