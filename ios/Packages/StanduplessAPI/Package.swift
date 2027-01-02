// swift-tools-version: 6.2

import PackageDescription

/// The manifest for the package that describes and calls the Standupless API.
let package = Package(
    name: "StanduplessAPI",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "StanduplessAPI", targets: ["StanduplessAPI"])
    ],
    dependencies: [
        .package(url: "https://github.com/apple/swift-http-types", exact: "1.9.0"),
        .package(url: "https://github.com/apple/swift-openapi-generator", exact: "1.14.4"),
        .package(url: "https://github.com/apple/swift-openapi-runtime", exact: "1.13.4"),
        .package(url: "https://github.com/apple/swift-openapi-urlsession", exact: "1.4.0"),
    ],
    targets: [
        .target(
            name: "StanduplessAPI",
            dependencies: [
                .product(name: "HTTPTypes", package: "swift-http-types"),
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
                .product(name: "OpenAPIURLSession", package: "swift-openapi-urlsession"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)],
            plugins: ["GenerateAPIClient"]
        ),
        .plugin(
            name: "GenerateAPIClient",
            capability: .buildTool(),
            dependencies: [
                "NormalizeSchema",
                .product(name: "swift-openapi-generator", package: "swift-openapi-generator"),
            ]
        ),
        .executableTarget(
            name: "NormalizeSchema",
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "NormalizeSchemaTests",
            dependencies: ["NormalizeSchema"],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
        .testTarget(
            name: "StanduplessAPITests",
            dependencies: [
                "StanduplessAPI",
                .product(name: "HTTPTypes", package: "swift-http-types"),
                .product(name: "OpenAPIRuntime", package: "swift-openapi-runtime"),
                .product(name: "OpenAPIURLSession", package: "swift-openapi-urlsession"),
            ],
            swiftSettings: [.treatAllWarnings(as: .error)]
        ),
    ]
)
