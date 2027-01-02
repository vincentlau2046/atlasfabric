//go:build !windows

package main

func HasInteractiveDesktop() bool { return false }

func RunTray(root string, defaultPort int, smokeExitMs int) int {
	emitJSON(map[string]any{"ok": true, "available": false, "reason": "non_windows"})
	return 0
}

func RunTrayQuit(root string) (map[string]any, error) {
	return map[string]any{"ok": true, "signaled": false, "reason": "non_windows"}, nil
}
