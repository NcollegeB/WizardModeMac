// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "WizardModeMac",
    platforms: [.macOS(.v14)],
    products: [
        .library(name: "WizardModeCore", targets: ["WizardModeCore"]),
        .executable(name: "WizardModeMac", targets: ["WizardModeMac"])
    ],
    targets: [
        .target(name: "WizardModeCore", resources: [.copy("Resources/OfficialWindowKeys.exe")]),
        .executableTarget(name: "WizardModeMac", dependencies: ["WizardModeCore"]),
        .testTarget(name: "WizardModeCoreTests", dependencies: ["WizardModeCore"])
    ]
)
