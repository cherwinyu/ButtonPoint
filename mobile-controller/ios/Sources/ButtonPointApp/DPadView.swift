import SwiftUI

public struct DPadView: View {
    @ObservedObject var model: ButtonPointAppModel

    public var body: some View {
        VStack(spacing: 24) {
            VStack(spacing: 12) {
                Button { model.triggerAction("keyboard.arrow.up") } label: {
                    Image(systemName: "chevron.up").frame(width: 56, height: 56)
                }
                HStack(spacing: 24) {
                    Button { model.triggerAction("keyboard.arrow.left") } label: {
                        Image(systemName: "chevron.left").frame(width: 56, height: 56)
                    }
                    Button { model.triggerAction("keyboard.enter") } label: {
                        Text("OK").fontWeight(.semibold).frame(width: 64, height: 64)
                    }
                    .buttonStyle(.borderedProminent)
                    .accessibilityIdentifier("bp.dpad.stick")
                    Button { model.triggerAction("keyboard.arrow.right") } label: {
                        Image(systemName: "chevron.right").frame(width: 56, height: 56)
                    }
                }
                Button { model.triggerAction("keyboard.arrow.down") } label: {
                    Image(systemName: "chevron.down").frame(width: 56, height: 56)
                }
            }
            .buttonStyle(.bordered)
            .accessibilityIdentifier("bp.dpad.ring")

            Button {
                model.triggerAction(model.voiceReady ? "voice_end" : "voice_start")
            } label: {
                Label(
                    model.voiceReady ? "Release to Send Voice" : "Hold to Speak (streaming_v2)",
                    systemImage: "mic.fill"
                )
                .frame(maxWidth: .infinity, minHeight: 52)
            }
            .buttonStyle(.borderedProminent)
            .accessibilityIdentifier("bp.dpad.voice_hold")
            .padding(.horizontal, 24)
        }
        .padding()
    }
}
