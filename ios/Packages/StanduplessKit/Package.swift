// swift-tools-version: 6.2

import PackageDescription

/// The manifest for the package that holds app logic with no user interface.
let package = Package(
    name: "StanduplessKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "StanduplessKit", targets: ["StanduplessKit"])
    ],
    dependencies: [
        .package(path: "../StanduplessAPI"),
        .package(url: "https://github.com/apple/swift-http-types", exact: "1.9.0"),
        .package(url: "https://github.com/apple/swift-openapi-runtime", exact: "1.13.4"),
    ],
    targets: [
        .target(
            name: "StanduplessKit",
            dependencies: [
                "StanduplessAPI",
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .target(
            name: "StagingGate",
            dependencies: [
                "StanduplessAPI",
                .product(name: "HTTPTypes", package: "swift-http-types"),
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "StagingGateTests",
            dependencies: [
                "StagingGate",
                "StanduplessAPI",
                .product(name: "HTTPTypes", package: "swift-http-types"),
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "StanduplessKitTests",
            dependencies: [
                "StanduplessKit",
                .product(name: "HTTPTypes", package: "swift-http-types"),
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
    ]
)
