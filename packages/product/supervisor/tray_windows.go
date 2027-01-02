//go:build windows

package main

import (
	"encoding/json"
	"fmt"
	"os"
	"syscall"
	"time"
	"unsafe"
)

var (
	modUser32  = syscall.NewLazyDLL("user32.dll")
	modShell32 = syscall.NewLazyDLL("shell32.dll")

	procGetProcessWinSta   = modUser32.NewProc("GetProcessWindowStation")
	procGetUserObjInfoW    = modUser32.NewProc("GetUserObjectInformationW")
	procRegisterClassExW   = modUser32.NewProc("RegisterClassExW")
	procCreateWindowExW    = modUser32.NewProc("CreateWindowExW")
	procDestroyWindow      = modUser32.NewProc("DestroyWindow")
	procDefWindowProcW     = modUser32.NewProc("DefWindowProcW")
	procGetMessageW        = modUser32.NewProc("GetMessageW")
	procTranslateMessage   = modUser32.NewProc("TranslateMessage")
	procDispatchMessageW   = modUser32.NewProc("DispatchMessageW")
	procPostMessageW       = modUser32.NewProc("PostMessageW")
	procPostQuitMessage    = modUser32.NewProc("PostQuitMessage")
	procLoadIconW          = modUser32.NewProc("LoadIconW")
	procCreatePopupMenu    = modUser32.NewProc("CreatePopupMenu")
	procAppendMenuW        = modUser32.NewProc("AppendMenuW")
	procDestroyMenu        = modUser32.NewProc("DestroyMenu")
	procTrackPopupMenu     = modUser32.NewProc("TrackPopupMenu")
	procSetForegroundWnd   = modUser32.NewProc("SetForegroundWindow")
	procGetCursorPos       = modUser32.NewProc("GetCursorPos")
	procOpenClipboard      = modUser32.NewProc("OpenClipboard")
	procEmptyClipboard     = modUser32.NewProc("EmptyClipboard")
	procSetClipboardData   = modUser32.NewProc("SetClipboardData")
	procCloseClipboard     = modUser32.NewProc("CloseClipboard")
	procGlobalAlloc        = modKernel32.NewProc("GlobalAlloc")
	procGlobalLock         = modKernel32.NewProc("GlobalLock")
	procGlobalUnlock       = modKernel32.NewProc("GlobalUnlock")
	procOpenEventW         = modKernel32.NewProc("OpenEventW")
	procShellNotifyIconW   = modShell32.NewProc("Shell_NotifyIconW")
	procShellExecuteW      = modShell32.NewProc("ShellExecuteW")
)

const (
	uoiFlags   = 1
	wsfVisible = 0x0001

	wmApp       = 0x8000
	wmTrayIcon  = wmApp + 1
	wmTrayQuit  = wmApp + 2
	wmCommand   = 0x0111
	wmDestroy   = 0x0002
	wmRButtonUp = 0x0205
	wmLButtonDb = 0x0203

	nimAdd    = 0x00000000
	nimModify = 0x00000001
	nimDelete = 0x00000002

	nifMessage = 0x00000001
	nifIcon    = 0x00000002
	nifTip     = 0x00000004

	mfString    = 0x00000000
	mfSeparator = 0x00000800
	tpmLeftAlgn = 0x0000
	tpmBottom   = 0x0020
	tpmNonotify = 0x0080
	tpmReturn   = 0x0100

	idiApplication = 32512
	cfUnicodeText  = 13
	gmemMoveable   = 0x0002
	eventModifySt  = 0x0002

	menuOpenWebUI = 1001
	menuCopyAPI   = 1002
	menuStartGW   = 1003
	menuStopGW    = 1004
	menuRestartGW = 1005
	menuQuitTray  = 1006
)

type winUserObjectFlags struct {
	Inherit  uint32
	Reserved uint32
	Flags    uint32
}

type winWndClassExW struct {
	CbSize        uint32
	Style         uint32
	LpfnWndProc   uintptr
	CbClsExtra    int32
	CbWndExtra    int32
	HInstance     uintptr
	HIcon         uintptr
	HCursor       uintptr
	HbrBackground uintptr
	LpszMenuName  *uint16
	LpszClassName *uint16
	HIconSm       uintptr
}

type winPoint struct {
	X int32
	Y int32
}

type winMsg struct {
	HWnd    uintptr
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	Pt      winPoint
}

type winNotifyIconDataW struct {
	CbSize            uint32
	HWnd              uintptr
	UID               uint32
	UFlags            uint32
	UCallbackMessage  uint32
	HIcon             uintptr
	SzTip             [128]uint16
	DwState           uint32
	DwStateMask       uint32
	SzInfo            [256]uint16
	UTimeoutOrVersion uint32
	SzInfoTitle       [64]uint16
	DwInfoFlags       uint32
	GuidItem          [16]byte
	HBalloonIcon      uintptr
}

// HasInteractiveDesktop detects whether the current session has a visible Win32 desktop.
// SSH/non-interactive sessions or ATLASFABRIC_TRAY_HEADLESS=1 cleanly degrade (AC-34c).
func HasInteractiveDesktop() bool {
	if os.Getenv("ATLASFABRIC_TRAY_HEADLESS") == "1" {
		return false
	}
	hWinsta, _, _ := procGetProcessWinSta.Call()
	if hWinsta == 0 {
		return false
	}
	var uof winUserObjectFlags
	var needed uint32
	r1, _, _ := procGetUserObjInfoW.Call(hWinsta, uoiFlags, uintptr(unsafe.Pointer(&uof)), unsafe.Sizeof(uof), uintptr(unsafe.Pointer(&needed)))
	if r1 == 0 {
		return false
	}
	return (uof.Flags & wsfVisible) != 0
}

type traySnapshot struct {
	Version     string
	State       string
	Port        int
	LastError   string
	ProxySource string
}

func fetchTraySnapshot(root string, defaultPort int) traySnapshot {
	snap := traySnapshot{
		Version:     SupervisorVersion,
		State:       "stopped",
		Port:        defaultPort,
		ProxySource: "unknown",
	}
	if resp, err := CallSupervisorPipe(root, "status", "", "", nil, 2*time.Second, 0); err == nil && resp.OK && resp.Data != nil {
		if v, ok := resp.Data["running_version"].(string); ok && v != "" {
			snap.Version = v
		}
		if s, ok := resp.Data["state"].(string); ok && s != "" {
			snap.State = s
		}
		if p, ok := resp.Data["port"].(float64); ok && int(p) > 0 {
			snap.Port = int(p)
		}
		if le, ok := resp.Data["last_error_code"].(string); ok {
			snap.LastError = le
		}
	}
	if snap.Port <= 0 {
		snap.Port = 9200
	}
	if snap.State == "running" || snap.State == "degraded" {
		cli := LocalDirectHTTPClient(1500 * time.Millisecond)
		if r, err := cli.Get(fmt.Sprintf("http://127.0.0.1:%d/admin/network", snap.Port)); err == nil {
			var nj map[string]any
			if json.NewDecoder(r.Body).Decode(&nj) == nil {
				if rt, ok := nj["runtime"].(map[string]any); ok {
					mode, _ := rt["effective_mode"].(string)
					src, _ := rt["mode_source"].(string)
					if mode != "" {
						snap.ProxySource = mode
						if src != "" {
							snap.ProxySource = mode + "(" + src + ")"
						}
					}
				}
			}
			_ = r.Body.Close()
		}
	}
	return snap
}

func formatTrayTooltip(s traySnapshot) string {
	tip := fmt.Sprintf("AtlasFabric %s | %s | proxy:%s", s.Version, s.State, s.ProxySource)
	if s.LastError != "" {
		tip += " | err:" + RedactText(s.LastError)
	}
	runes := []rune(tip)
	if len(runes) > 124 {
		tip = string(runes[:124]) + "..."
	}
	return tip
}

func setWinClipboardText(text string) {
	u16 := syscall.StringToUTF16(text)
	byteLen := uintptr(len(u16) * 2)
	hMem, _, _ := procGlobalAlloc.Call(gmemMoveable, byteLen)
	if hMem == 0 {
		return
	}
	ptr, _, _ := procGlobalLock.Call(hMem)
	if ptr == 0 {
		return
	}
	dst := unsafe.Slice((*uint16)(unsafe.Pointer(ptr)), len(u16))
	copy(dst, u16)
	procGlobalUnlock.Call(hMem)
	if r, _, _ := procOpenClipboard.Call(0); r != 0 {
		procEmptyClipboard.Call()
		procSetClipboardData.Call(cfUnicodeText, hMem)
		procCloseClipboard.Call()
	}
}

func openURLInBrowser(url string) {
	verb, _ := syscall.UTF16PtrFromString("open")
	target, _ := syscall.UTF16PtrFromString(url)
	procShellExecuteW.Call(0, uintptr(unsafe.Pointer(verb)), uintptr(unsafe.Pointer(target)), 0, 0, 1)
}

func RunTrayQuit(root string) (map[string]any, error) {
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, err
	}
	evName := TrayQuitEventName(sid, root)
	pName, err := syscall.UTF16PtrFromString(evName)
	if err != nil {
		return nil, err
	}
	hEv, _, _ := procOpenEventW.Call(eventModifySt, 0, uintptr(unsafe.Pointer(pName)))
	if hEv == 0 {
		return map[string]any{"ok": true, "signaled": false, "detail": "no_running_tray"}, nil
	}
	defer procCloseHandle.Call(hEv)
	procSetEvent.Call(hEv)
	return map[string]any{"ok": true, "signaled": true}, nil
}

// RunTray runs the current-user Windows native system tray connected to the protected Supervisor Named Pipe.
// Closing or quitting the tray NEVER stops the gateway (AC-34a).
func RunTray(root string, defaultPort int, smokeExitMs int) int {
	if !HasInteractiveDesktop() {
		emitJSON(map[string]any{
			"ok":        true,
			"available": false,
			"reason":    "no_interactive_desktop",
			"detail":    "当前会话无交互式桌面，托盘自动降级退出；CLI 与网关托管不受影响",
		})
		return 0
	}
	sid, err := GetCurrentUserSID()
	if err != nil {
		emitJSON(map[string]any{"ok": false, "error": "get_sid_failed", "detail": err.Error()})
		return 1
	}

	sd, err := sddlToSD(fmt.Sprintf("D:P(A;;GA;;;%s)", sid))
	if err != nil {
		emitJSON(map[string]any{"ok": false, "error": "sddl_failed", "detail": err.Error()})
		return 1
	}
	sa := winSecurityAttributes{
		Length:             uint32(unsafe.Sizeof(winSecurityAttributes{})),
		SecurityDescriptor: sd,
		InheritHandle:      0,
	}
	evNamePtr, _ := syscall.UTF16PtrFromString(TrayQuitEventName(sid, root))
	hQuitEv, _, _ := procCreateEventW.Call(uintptr(unsafe.Pointer(&sa)), 1, 0, uintptr(unsafe.Pointer(evNamePtr)))
	procLocalFree.Call(sd)
	if hQuitEv != 0 {
		defer procCloseHandle.Call(hQuitEv)
	}

	className, _ := syscall.UTF16PtrFromString("AtlasFabricTrayWnd_" + RootHash(root))
	var activeHwnd uintptr
	var curSnap = fetchTraySnapshot(root, defaultPort)

	var nid winNotifyIconDataW
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.UID = 1
	nid.UFlags = nifMessage | nifIcon | nifTip
	nid.UCallbackMessage = wmTrayIcon
	hIcon, _, _ := procLoadIconW.Call(0, idiApplication)
	nid.HIcon = hIcon
	copyTip := func(s string) {
		for i := range nid.SzTip {
			nid.SzTip[i] = 0
		}
		u := syscall.StringToUTF16(s)
		copy(nid.SzTip[:len(nid.SzTip)-1], u)
	}
	copyTip(formatTrayTooltip(curSnap))

	showMenu := func(hwnd uintptr) {
		hMenu, _, _ := procCreatePopupMenu.Call()
		if hMenu == 0 {
			return
		}
		defer procDestroyMenu.Call(hMenu)
		addItem := func(id uintptr, label string) {
			p, _ := syscall.UTF16PtrFromString(label)
			procAppendMenuW.Call(hMenu, mfString, id, uintptr(unsafe.Pointer(p)))
		}
		addItem(menuOpenWebUI, "Open WebUI")
		addItem(menuCopyAPI, "Copy API Base")
		procAppendMenuW.Call(hMenu, mfSeparator, 0, 0)
		addItem(menuStartGW, "Start Gateway")
		addItem(menuStopGW, "Stop Gateway")
		addItem(menuRestartGW, "Restart Gateway")
		procAppendMenuW.Call(hMenu, mfSeparator, 0, 0)
		addItem(menuQuitTray, "Quit Tray (Keep Gateway)")

		var pt winPoint
		procGetCursorPos.Call(uintptr(unsafe.Pointer(&pt)))
		procSetForegroundWnd.Call(hwnd)
		cmdID, _, _ := procTrackPopupMenu.Call(hMenu, tpmLeftAlgn|tpmBottom|tpmNonotify|tpmReturn, uintptr(pt.X), uintptr(pt.Y), 0, hwnd, 0)
		switch cmdID {
		case menuOpenWebUI:
			openURLInBrowser(fmt.Sprintf("http://127.0.0.1:%d/", curSnap.Port))
		case menuCopyAPI:
			setWinClipboardText(fmt.Sprintf("http://127.0.0.1:%d/v1", curSnap.Port))
		case menuStartGW:
			go CallSupervisorPipe(root, "start", "tray-start-"+RandomHex(6), "", map[string]any{"port": curSnap.Port}, 35*time.Second, 0)
		case menuStopGW:
			go CallSupervisorPipe(root, "stop", "tray-stop-"+RandomHex(6), "", map[string]any{"mark_session_stopped": true}, 35*time.Second, 0)
		case menuRestartGW:
			go CallSupervisorPipe(root, "restart", "tray-restart-"+RandomHex(6), "", map[string]any{"port": curSnap.Port}, 40*time.Second, 0)
		case menuQuitTray:
			procDestroyWindow.Call(hwnd)
		}
	}

	wndProc := syscall.NewCallback(func(hwnd uintptr, msg uint32, wParam, lParam uintptr) uintptr {
		switch msg {
		case wmTrayIcon:
			if lParam == wmRButtonUp {
				showMenu(hwnd)
				return 0
			}
			if lParam == wmLButtonDb {
				openURLInBrowser(fmt.Sprintf("http://127.0.0.1:%d/", curSnap.Port))
				return 0
			}
		case wmTrayQuit:
			procDestroyWindow.Call(hwnd)
			return 0
		case wmDestroy:
			procShellNotifyIconW.Call(nimDelete, uintptr(unsafe.Pointer(&nid)))
			procPostQuitMessage.Call(0)
			return 0
		}
		r, _, _ := procDefWindowProcW.Call(hwnd, uintptr(msg), wParam, lParam)
		return r
	})

	wc := winWndClassExW{
		CbSize:        uint32(unsafe.Sizeof(winWndClassExW{})),
		LpfnWndProc:   wndProc,
		LpszClassName: className,
	}
	procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))
	hwnd, _, _ := procCreateWindowExW.Call(0, uintptr(unsafe.Pointer(className)), uintptr(unsafe.Pointer(className)), 0, 0, 0, 0, 0, 0, 0, 0, 0)
	if hwnd == 0 {
		emitJSON(map[string]any{"ok": true, "available": false, "reason": "window_create_failed"})
		return 0
	}
	activeHwnd = hwnd
	nid.HWnd = hwnd
	added, _, _ := procShellNotifyIconW.Call(nimAdd, uintptr(unsafe.Pointer(&nid)))
	if added == 0 {
		procDestroyWindow.Call(hwnd)
		emitJSON(map[string]any{"ok": true, "available": false, "reason": "notify_icon_unavailable"})
		return 0
	}

	stopPoll := make(chan struct{})
	defer close(stopPoll)

	// Watch external tray-quit signal + optional smoke exit timer
	go func() {
		if smokeExitMs > 0 {
			time.Sleep(time.Duration(smokeExitMs) * time.Millisecond)
			procPostMessageW.Call(activeHwnd, wmTrayQuit, 0, 0)
			return
		}
		if hQuitEv == 0 {
			return
		}
		for {
			select {
			case <-stopPoll:
				return
			default:
				if w, _, _ := procWaitForSingleObject.Call(hQuitEv, 300); w == winWaitObject0 {
					procPostMessageW.Call(activeHwnd, wmTrayQuit, 0, 0)
					return
				}
			}
		}
	}()

	// Poll supervisor status + proxy source every 3s to refresh sanitized tooltip
	go func() {
		tk := time.NewTicker(3 * time.Second)
		defer tk.Stop()
		for {
			select {
			case <-stopPoll:
				return
			case <-tk.C:
				curSnap = fetchTraySnapshot(root, defaultPort)
				copyTip(formatTrayTooltip(curSnap))
				procShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&nid)))
			}
		}
	}()

	var m winMsg
	for {
		ret, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(ret) <= 0 {
			break
		}
		procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}
	emitJSON(map[string]any{
		"ok":        true,
		"available": true,
		"exited":    true,
		"tooltip":   formatTrayTooltip(curSnap),
	})
	return 0
}
