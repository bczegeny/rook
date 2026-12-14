// swift-tools-version: 5.9

import PackageDescription

let package = Package(
    name: "RookCore",
    platforms: [
        .iOS(.v17),
        .watchOS(.v10),
        .macOS(.v14),
    ],
    products: [
        .library(
            name: "RookCore",
            targets: ["RookCore"]
        ),
    ],
    targets: [
        .target(
            name: "RookCore"
        ),
        .testTarget(
            name: "RookCoreTests",
            dependencies: ["RookCore"]
        ),
    ]
)
