import SwiftUI

public struct TouchpadView: View {
    @ObservedObject var model: ButtonPointAppModel

    /// Hard-locked clearance above physical bottom edge (apple-layout-tokens-v1.json).
    public static let minBottomClearancePt: CGFloat = 110
    public static let horizontalInsetPt: CGFloat = 16
    public static let edgeGestureGuardPt: CGFloat = 20

    public var body: some View {
        VStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(Color.secondary.opacity(0.12))
                .overlay(
                    VStack(spacing: 6) {
                        Image(systemName: "hand.draw")
                            .font(.title2)
                        Text("Touchpad (|dx|,|dy| ≤ 128)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                )
                .gesture(
                    DragGesture(minimumDistance: 2)
                        .onChanged { value in
                            model.sendMove(
                                dx: Int(value.translation.width.rounded()),
                                dy: Int(value.translation.height.rounded())
                            )
                        }
                )
                .onTapGesture {
                    model.triggerAction("pointer.click.left")
                }
                .accessibilityIdentifier("bp.touchpad.surface")
                .padding(.horizontal, Self.horizontalInsetPt + Self.edgeGestureGuardPt)

            HStack(spacing: 12) {
                Button("Left Click") { model.triggerAction("pointer.click.left") }
                    .frame(maxWidth: .infinity, minHeight: 44)
                Button("Right Click") { model.triggerAction("pointer.click.right") }
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .buttonStyle(.bordered)
            .padding(.horizontal, Self.horizontalInsetPt)
        }
        .padding(.top, 12)
        // Reserve explicit bottom clearance so swipe-up Home Indicator never triggers accidental exits
        .padding(.bottom, max(24, Self.minBottomClearancePt - 64))
    }
}
