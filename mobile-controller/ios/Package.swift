// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "ButtonPointMobile",
    platforms: [
        .iOS(.v16),
        .macOS(.v14),
    ],
    products: [
        .library(name: "ButtonPointProtocol", targets: ["ButtonPointProtocol"]),
        .library(name: "ButtonPointApp", targets: ["ButtonPointApp"]),
    ],
    targets: [
        .target(
            name: "ButtonPointProtocol",
            path: "Sources/ButtonPointProtocol"
        ),
        .target(
            name: "ButtonPointApp",
            dependencies: ["ButtonPointProtocol"],
            path: "Sources/ButtonPointApp",
            resources: [
                .process("Resources")
            ]
        ),
        .testTarget(
            name: "ButtonPointProtocolTests",
            dependencies: ["ButtonPointProtocol"],
            path: "Tests/ButtonPointProtocolTests"
        ),
    ]
)
