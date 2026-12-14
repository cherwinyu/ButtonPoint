# Buttons, mappings, and actions

Configure clicks, double-clicks, long presses, and chords on the Buttons page. The routing path identifies the source and gesture, resolves the current mapping, and executes its action. To verify an action, first confirm the active profile and foreground application, then the specific gesture. Home-to-minimize, copy, and paste are mappable actions; defaults and actual behavior depend on the current profile.

- [Buttons page](../../../apps/windows/rc003/src/motedeck/qml/ButtonsPage.qml), [button routing](../../../apps/windows/rc003/src/motedeck/app_button_routing.py), [gestures](../../../apps/windows/rc003/src/motedeck/button_gesture.py), and [chords](../../../apps/windows/rc003/src/motedeck/button_combo.py).
- [Mapping resolution](../../../apps/windows/rc003/src/motedeck/key_mapping.py), [action execution](../../../apps/windows/rc003/src/motedeck/action_executor.py), and [Windows virtual HID](../../../apps/windows/rc003/src/motedeck/winuhid_host_windows.py).
- Regression entry points: [gestures](../../../apps/windows/rc003/tests/test_button_gesture.py), [minimize](../../../apps/windows/rc003/tests/test_minimize_foreground.py), and [clipboard actions](../../../apps/windows/rc003/tests/test_clipboard_actions.py). Verify held-key release, source deduplication, and application responses separately with real input.
