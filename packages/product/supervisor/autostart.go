package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"time"
	"unicode/utf16"
)

type AutostartConfig struct {
	SchemaVersion int    `json:"schema_version"`
	Enabled       bool   `json:"enabled"`
	TaskName      string `json:"task_name"`
	ExePath       string `json:"exe_path"`
	Port          int    `json:"port"`
	UpdatedAt     string `json:"updated_at"`
}

func xmlEscapeText(s string) string {
	var b bytes.Buffer
	_ = xml.EscapeText(&b, []byte(s))
	return b.String()
}

// BuildLogonTaskXML produces the Windows Task Scheduler 1.2 XML for current-user LeastPrivilege
// logon autostart with ExecutionTimeLimit disabled (PT0S) and zero proxy/secret parameters.
func BuildLogonTaskXML(sid, exePath, root string, port int) string {
	if port <= 0 {
		port = 9200
	}
	args := fmt.Sprintf(`logon-start --root "%s" --port %d`, root, port)
	return fmt.Sprintf(`<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>AtlasFabric current-user logon startup (zero credentials; inherits logon session env)</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>%s</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>%s</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>false</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>%s</Command>
      <Arguments>%s</Arguments>
    </Exec>
  </Actions>
</Task>
`, xmlEscapeText(sid), xmlEscapeText(sid), xmlEscapeText(exePath), xmlEscapeText(args))
}

func encodeUTF16LEWithBOM(s string) []byte {
	runes := utf16.Encode([]rune(s))
	out := make([]byte, 2+len(runes)*2)
	out[0] = 0xFF
	out[1] = 0xFE
	for i, r := range runes {
		binary.LittleEndian.PutUint16(out[2+i*2:], r)
	}
	return out
}

func LoadAutostartConfig(root string) *AutostartConfig {
	raw, err := os.ReadFile(AutostartStatePath(root))
	if err != nil {
		return nil
	}
	var cfg AutostartConfig
	if json.Unmarshal(raw, &cfg) != nil {
		return nil
	}
	return &cfg
}

func SaveAutostartConfig(root, sid string, cfg AutostartConfig) error {
	cfg.SchemaVersion = 1
	cfg.UpdatedAt = time.Now().UTC().Format(time.RFC3339)
	dst := AutostartStatePath(root)
	if err := os.MkdirAll(filepath.Dir(dst), 0o700); err != nil {
		return err
	}
	b, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil {
		return err
	}
	b = append(b, '\n')
	tmp := fmt.Sprintf("%s.%d.tmp", dst, os.Getpid())
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return err
	}
	if sid != "" {
		_ = RestrictPathACL(tmp, sid)
	}
	if err := os.Rename(tmp, dst); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	if sid != "" {
		_ = RestrictPathACL(dst, sid)
	}
	return nil
}

func schtasksPath() string {
	sysRoot := os.Getenv("SystemRoot")
	if sysRoot == "" {
		sysRoot = `C:\Windows`
	}
	p := filepath.Join(sysRoot, "System32", "schtasks.exe")
	if _, err := os.Stat(p); err == nil {
		return p
	}
	return "schtasks.exe"
}

func isPolicyDeniedOutput(out string) bool {
	low := strings.ToLower(out)
	return strings.Contains(low, "access is denied") ||
		strings.Contains(low, "拒绝访问") ||
		strings.Contains(low, "0x80070005") ||
		strings.Contains(low, "policy")
}

func RunAutostartEnable(root, exePath string, port int) (map[string]any, string, string) {
	if runtime.GOOS != "windows" {
		return nil, "windows_only", "autostart 仅支持 Windows"
	}
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, "get_sid_failed", err.Error()
	}
	if port <= 0 {
		port = 9200
	}
	if exePath == "" {
		exePath = filepath.Join(root, "supervisor", "af-supervisor.exe")
	}
	if _, err := os.Stat(exePath); err != nil {
		return nil, "supervisor_binary_missing", fmt.Sprintf("缺少固定宿主路径：%s", exePath)
	}
	taskName := AutostartTaskName(sid, root)
	xmlStr := BuildLogonTaskXML(sid, exePath, root, port)

	if err := os.MkdirAll(filepath.Join(root, "state"), 0o700); err != nil {
		return nil, "state_dir_failed", err.Error()
	}
	tmpXml := filepath.Join(root, "state", fmt.Sprintf(".task-%d-%s.xml", os.Getpid(), RandomHex(4)))
	if err := os.WriteFile(tmpXml, encodeUTF16LEWithBOM(xmlStr), 0o600); err != nil {
		return nil, "write_xml_failed", err.Error()
	}
	defer os.Remove(tmpXml)
	_ = RestrictPathACL(tmpXml, sid)

	cmd := exec.Command(schtasksPath(), "/Create", "/TN", taskName, "/XML", tmpXml, "/F")
	outBytes, err := cmd.CombinedOutput()
	outStr := strings.TrimSpace(string(outBytes))
	if err != nil {
		if isPolicyDeniedOutput(outStr) {
			return map[string]any{
				"task_name":       taskName,
				"manual_fallback": fmt.Sprintf(`atlasfabric start --root "%s" --port %d`, root, port),
			}, "autostart_policy_denied", "组织策略拒绝注册计划任务，请继续使用 atlasfabric start 手动启动"
		}
		return map[string]any{"task_name": taskName}, "autostart_register_failed", RedactText(outStr + " " + err.Error())
	}

	cfg := AutostartConfig{
		Enabled:  true,
		TaskName: taskName,
		ExePath:  exePath,
		Port:     port,
	}
	if err := SaveAutostartConfig(root, sid, cfg); err != nil {
		return nil, "save_autostart_failed", err.Error()
	}
	return map[string]any{
		"enabled":                       true,
		"task_registered":               true,
		"task_name":                     taskName,
		"exe_path":                      exePath,
		"port":                          port,
		"run_level":                     "LeastPrivilege",
		"execution_time_limit_disabled": true,
		"root":                          root,
	}, "", ""
}

func RunAutostartDisable(root string) (map[string]any, string, string) {
	if runtime.GOOS != "windows" {
		return nil, "windows_only", "autostart 仅支持 Windows"
	}
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, "get_sid_failed", err.Error()
	}
	taskName := AutostartTaskName(sid, root)
	cmd := exec.Command(schtasksPath(), "/Delete", "/TN", taskName, "/F")
	outBytes, err := cmd.CombinedOutput()
	outStr := strings.TrimSpace(string(outBytes))
	removed := err == nil
	if err != nil {
		low := strings.ToLower(outStr)
		// 仅允许「任务不存在」视为幂等成功；其他拒绝访问报错
		if !strings.Contains(low, "cannot find") && !strings.Contains(low, "找不到") && !strings.Contains(low, "does not exist") {
			if isPolicyDeniedOutput(outStr) {
				return map[string]any{"task_name": taskName}, "autostart_policy_denied", RedactText(outStr)
			}
		}
	}
	prev := LoadAutostartConfig(root)
	port := 9200
	exe := filepath.Join(root, "supervisor", "af-supervisor.exe")
	if prev != nil {
		if prev.Port > 0 {
			port = prev.Port
		}
		if prev.ExePath != "" {
			exe = prev.ExePath
		}
	}
	_ = SaveAutostartConfig(root, sid, AutostartConfig{
		Enabled:  false,
		TaskName: taskName,
		ExePath:  exe,
		Port:     port,
	})
	return map[string]any{
		"enabled":         false,
		"task_registered": false,
		"task_removed":    removed,
		"task_name":       taskName,
		"root":            root,
	}, "", ""
}

func RunAutostartStatus(root string) (map[string]any, string, string) {
	if runtime.GOOS != "windows" {
		return nil, "windows_only", "autostart 仅支持 Windows"
	}
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, "get_sid_failed", err.Error()
	}
	taskName := AutostartTaskName(sid, root)
	cmd := exec.Command(schtasksPath(), "/Query", "/TN", taskName, "/XML")
	outBytes, err := cmd.CombinedOutput()
	registered := err == nil
	xmlOut := string(outBytes)
	timeLimitDisabled := registered && strings.Contains(xmlOut, "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>")
	// Windows Task Scheduler 导出 XML 时会规范化省略默认值 <RunLevel>LeastPrivilege</RunLevel>，
	// 仅提权任务会显式输出 <RunLevel>HighestAvailable</RunLevel>。
	leastPriv := registered && !strings.Contains(strings.ToLower(xmlOut), "highestavailable")

	cfg := LoadAutostartConfig(root)
	enabled := registered && (cfg == nil || cfg.Enabled)

	sm, smErr := NewStateMachine(SupervisorStatePath(root), sid, DefaultTimingConfig(), nil)
	sessionStopped := false
	stoppedSessionID := ""
	supState := StateStopped
	if smErr == nil {
		snap := sm.Snapshot()
		sessionStopped = snap.SessionStopped
		stoppedSessionID = snap.StoppedSessionID
		supState = snap.State
	}
	curSess, _ := GetLogonSessionID()

	return map[string]any{
		"enabled":                       enabled,
		"task_registered":               registered,
		"task_name":                     taskName,
		"exe_path":                      func() string { if cfg != nil { return cfg.ExePath }; return "" }(),
		"port":                          func() int { if cfg != nil && cfg.Port > 0 { return cfg.Port }; return 9200 }(),
		"execution_time_limit_disabled": timeLimitDisabled,
		"least_privilege":               leastPriv,
		"session_stopped":               sessionStopped,
		"stopped_session_id":            stoppedSessionID,
		"current_session_id":            curSess,
		"supervisor_state":              supState,
		"root":                          root,
	}, "", ""
}

// RunLogonStart is executed by the Windows Task Scheduler LogonTrigger task.
// It inherits the logon session's actual environment (never copied into XML/registry),
// respects session_stopped for the same logon LUID, and blocks when maintenance/failed/recovery_required.
func RunLogonStart(root string, port int, overrideSessionID string) (map[string]any, error) {
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, err
	}
	cfg := LoadAutostartConfig(root)
	if cfg != nil && !cfg.Enabled {
		return map[string]any{"action": "skipped", "reason": "autostart_disabled"}, nil
	}
	if port <= 0 && cfg != nil && cfg.Port > 0 {
		port = cfg.Port
	}
	if port <= 0 {
		port = 9200
	}
	sessID := overrideSessionID
	if sessID == "" {
		sessID, _ = GetLogonSessionID()
	}

	sm, err := NewStateMachine(SupervisorStatePath(root), sid, DefaultTimingConfig(), nil)
	if err != nil {
		return nil, err
	}
	allow, reason := sm.ShouldLogonStart(sessID)
	if !allow {
		return map[string]any{
			"action":             "skipped",
			"reason":             reason,
			"current_session_id": sessID,
			"state":              sm.Snapshot().State,
		}, nil
	}

	// Ensure Supervisor daemon is running (inheriting THIS logon process's real environment!)
	if _, err := CallSupervisorPipe(root, "handshake", "", "", nil, 1500*time.Millisecond, 0); err != nil {
		selfExe, err := os.Executable()
		if err != nil {
			return nil, err
		}
		cmd := exec.Command(selfExe, "run", "--root", root, "--port", fmt.Sprintf("%d", port))
		if err := cmd.Start(); err != nil {
			return nil, fmt.Errorf("spawn_supervisor_failed: %w", err)
		}
		deadline := time.Now().Add(8 * time.Second)
		ready := false
		for time.Now().Before(deadline) {
			if _, err := CallSupervisorPipe(root, "handshake", "", "", nil, 1500*time.Millisecond, 0); err == nil {
				ready = true
				break
			}
			time.Sleep(150 * time.Millisecond)
		}
		if !ready {
			return nil, errors.New("supervisor_handshake_timeout")
		}
	}

	// 幂等键按登录会话 LUID 作用域绑定（同一登录会话内重复触发最多启动一次）
	reqID := "logon-" + hashHex16(sessID+"|"+NormalizeRootIdentity(root))
	resp, err := CallSupervisorPipe(root, "start", reqID, "", map[string]any{"port": port}, 38*time.Second, 0)
	if err != nil {
		return nil, err
	}
	if !resp.OK && resp.Error != "already_running" {
		return map[string]any{"action": "failed", "error": resp.Error, "detail": resp.Detail}, errors.New(resp.Error)
	}
	return map[string]any{
		"action":             "started",
		"replayed":           resp.Replayed,
		"current_session_id": sessID,
		"supervisor":         resp.Data,
	}, nil
}
