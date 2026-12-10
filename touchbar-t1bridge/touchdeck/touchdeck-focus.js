// KWin script loaded by touchdeck.py: tells TouchDeck which window has focus.
// Works with Plasma 6 (workspace.windowActivated) and Plasma 5 (workspace.clientActivated).
function report(w) {
    var cls = w ? String(w.resourceClass || "") : "";
    var name = w ? String(w.resourceName || "") : "";
    var caption = w ? String(w.caption || "") : "";
    callDBus("org.touchdeck.Daemon", "/org/touchdeck/Daemon", "org.touchdeck.Daemon", "Focus", cls, name, caption);
}
if (workspace.windowActivated) {
    workspace.windowActivated.connect(report);
    report(workspace.activeWindow);
} else if (workspace.clientActivated) {
    workspace.clientActivated.connect(report);
    report(workspace.activeClient);
}
