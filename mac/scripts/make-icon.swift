// Renders Resources/AppIcon.icns: a two-bay NAS front in paper, with a blue status light
// on each bay, on a warm ink tile in the macOS icon grid (DESIGN.md colors). Flat: tonal
// layers only, no gradients or shadows.
// Run from mac/:  swift scripts/make-icon.swift
import AppKit

func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> NSColor {
    NSColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
}
let tileInk = color(0x141413), paper = color(0xF2F0EA), paperShade = color(0xD6D2C7)
let bay = color(0x1F1F1D), blue = color(0x4C8DFF), edge = color(0xF2F0EA, 0.10)

/// Draws in a 1024-point space with y pointing down, like the SVG it was designed in.
func rect(_ x: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat, r: CGFloat, _ fill: NSColor, _ s: CGFloat) {
    fill.setFill()
    let flipped = NSRect(x: x * s, y: (1024 - y - h) * s, width: w * s, height: h * s)
    NSBezierPath(roundedRect: flipped, xRadius: r * s, yRadius: r * s).fill()
}

func render(_ size: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(size) / 1024
    // Apple's grid: an 824pt tile centred on the 1024 canvas, ~185pt corners, and a hairline edge.
    rect(100, 100, 824, 824, r: 185, tileInk, s)
    edge.setStroke()
    let border = NSBezierPath(roundedRect: NSRect(x: 102 * s, y: 102 * s, width: 820 * s, height: 820 * s),
                              xRadius: 183 * s, yRadius: 183 * s)
    border.lineWidth = 4 * s
    border.stroke()
    // The NAS: a shaded body, then the paper front 28pt shorter, so a base shows under it.
    rect(262, 238, 500, 572, r: 64, paperShade, s)
    rect(262, 238, 500, 544, r: 64, paper, s)
    // Two drive bays, each with a handle line and a status light.
    for top: CGFloat in [304, 520] {
        rect(318, top, 388, 176, r: 28, bay, s)
        rect(354, top + 81, 196, 14, r: 7, color(0xF2F0EA, 0.18), s)
        if size >= 64 { // the light reads as noise below 64px
            rect(632, top + 66, 44, 44, r: 22, blue, s)
        } else {
            rect(628, top + 62, 52, 52, r: 26, blue, s)
        }
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

let iconset = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("AppIcon.iconset")
try? FileManager.default.removeItem(at: iconset)
try! FileManager.default.createDirectory(at: iconset, withIntermediateDirectories: true)
for base in [16, 32, 128, 256, 512] {
    try! render(base).write(to: iconset.appendingPathComponent("icon_\(base)x\(base).png"))
    try! render(base * 2).write(to: iconset.appendingPathComponent("icon_\(base)x\(base)@2x.png"))
}
if CommandLine.arguments.contains("--preview") {
    try! render(1024).write(to: URL(fileURLWithPath: "build/AppIcon-preview.png"))
}
let task = Process()
task.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
task.arguments = ["-c", "icns", iconset.path, "-o", "Resources/AppIcon.icns"]
try! task.run()
task.waitUntilExit()
print(task.terminationStatus == 0 ? "wrote Resources/AppIcon.icns" : "iconutil failed")
