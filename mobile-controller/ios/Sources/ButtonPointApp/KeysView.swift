import SwiftUI

public struct KeysView: View {
    @ObservedObject var model: ButtonPointAppModel
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var columns: [GridItem] {
        let count = dynamicTypeSize >= .accessibility1 ? 1 : 2
        return Array(repeating: GridItem(.flexible(), spacing: 10), count: count)
    }

    private let groups: [(String, [(String, String)])] = [
        ("Navigation", [("Escape", "keyboard.escape"), ("Tab", "keyboard.tab"), ("Page Up", "keyboard.page_up"), ("Page Down", "keyboard.page_down")]),
        ("Editing", [("Copy", "keyboard.copy"), ("Paste", "keyboard.paste"), ("Backspace", "keyboard.backspace"), ("Enter", "keyboard.enter")]),
        ("Window", [("Switch App", "window.switch_app"), ("Minimize", "window.minimize_foreground")]),
        ("Media", [("Vol -", "media.volume_down"), ("Vol +", "media.volume_up"), ("Mute", "media.mute"), ("Play/Pause", "media.play_pause")]),
    ]

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                ForEach(groups, id: \.0) { group in
                    Text(group.0)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.secondary)
                    LazyVGrid(columns: columns, spacing: 10) {
                        ForEach(group.1, id: \.1) { item in
                            Button(item.0) {
                                model.triggerAction(item.1)
                            }
                            .frame(maxWidth: .infinity, minHeight: 44)
                            .buttonStyle(.bordered)
                        }
                    }
                }
            }
            .padding(16)
        }
    }
}
