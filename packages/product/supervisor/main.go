package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"time"
)

func emitJSON(v any) {
	b, _ := json.Marshal(v)
	_, _ = os.Stdout.Write(append(b, '\n'))
}

func cmdVersion() int {
	emitJSON(map[string]any{
		"ok":                 true,
		"supervisor_version": SupervisorVersion,
		"protocol_version":   SupervisorProtocolVersion,
		"capabilities":       CurrentCapabilities(),
	})
	return 0
}

func cmdRun(args []string) int {
	fs := flag.NewFlagSet("run", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	port := fs.Int("port", 9200, "default gateway port")
	proxyMode := fs.String("proxy-mode", "", "optional CLI proxy mode override")
	pkgManifest := fs.String("package-manifest", "", "optional package.json path")
	healthMs := fs.Int("health-interval-ms", 10000, "health probe interval ms")
	backoffUnitMs := fs.Int("backoff-unit-ms", 1000, "backoff unit ms (default 1000ms => 1/2/4/8/16s)")
	startGraceMs := fs.Int("start-grace-ms", 30000, "startup grace timeout ms")
	stopDrainMs := fs.Int("stop-drain-ms", 30000, "stop drain timeout ms")
	if err := fs.Parse(args); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	cfg := DefaultTimingConfig()
	if *healthMs >= 200 {
		cfg.HealthInterval = time.Duration(*healthMs) * time.Millisecond
	}
	if *backoffUnitMs >= 50 {
		unit := time.Duration(*backoffUnitMs) * time.Millisecond
		cfg.BackoffSteps = []time.Duration{1 * unit, 2 * unit, 4 * unit, 8 * unit, 16 * unit}
	}
	if *startGraceMs >= 1000 {
		cfg.StartGrace = time.Duration(*startGraceMs) * time.Millisecond
	}
	if *stopDrainMs >= 500 {
		cfg.StopDrain = time.Duration(*stopDrainMs) * time.Millisecond
	}

	d, err := NewSupervisorDaemon(*root, *port, *proxyMode, *pkgManifest, cfg)
	if err != nil {
		emitJSON(map[string]any{"ok": false, "error": "supervisor_init_failed", "detail": err.Error()})
		return 1
	}
	d.Run()
	return 0
}

func cmdCtl(args []string) int {
	fs := flag.NewFlagSet("ctl", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	action := fs.String("action", "status", "action name")
	requestID := fs.String("request-id", "", "idempotency request_id")
	expectedInst := fs.String("expected-instance", "", "expected supervisor instance_id")
	paramsJSON := fs.String("params", "", "JSON object params")
	timeoutMs := fs.Int("timeout-ms", 15000, "pipe timeout ms")
	overrideLen := fs.Uint("override-frame-len", 0, "optional oversize frame test length")
	if err := fs.Parse(args); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	var params map[string]any
	if *paramsJSON != "" {
		if err := json.Unmarshal([]byte(*paramsJSON), &params); err != nil {
			emitJSON(map[string]any{"ok": false, "error": "invalid_params_json", "detail": err.Error()})
			return 2
		}
	}
	resp, err := CallSupervisorPipe(*root, *action, *requestID, *expectedInst, params, time.Duration(*timeoutMs)*time.Millisecond, uint32(*overrideLen))
	if err != nil {
		emitJSON(map[string]any{
			"ok":     false,
			"error":  err.Error(),
			"detail": fmt.Sprintf("连接宿主管道失败（action=%s）", *action),
		})
		return 1
	}
	emitJSON(resp)
	if !resp.OK {
		return 1
	}
	return 0
}

func cmdAutostart(args []string) int {
	if len(args) < 1 {
		emitJSON(map[string]any{"ok": false, "error": "usage", "detail": "af-supervisor autostart <enable|disable|status> --root R [--port P] [--exe E]"})
		return 2
	}
	sub := args[0]
	fs := flag.NewFlagSet("autostart", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	port := fs.Int("port", 9200, "gateway port")
	exePath := fs.String("exe", "", "fixed supervisor exe path")
	if err := fs.Parse(args[1:]); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	var data map[string]any
	var errCode, errDetail string
	switch sub {
	case "enable":
		data, errCode, errDetail = RunAutostartEnable(*root, *exePath, *port)
	case "disable":
		data, errCode, errDetail = RunAutostartDisable(*root)
	case "status":
		data, errCode, errDetail = RunAutostartStatus(*root)
	default:
		emitJSON(map[string]any{"ok": false, "error": "unknown_autostart_subcommand", "detail": sub})
		return 2
	}
	if errCode != "" {
		out := map[string]any{"ok": false, "error": errCode, "detail": errDetail}
		for k, v := range data {
			out[k] = v
		}
		emitJSON(out)
		return 1
	}
	out := map[string]any{"ok": true}
	for k, v := range data {
		out[k] = v
	}
	emitJSON(out)
	return 0
}

func cmdLogonStart(args []string) int {
	fs := flag.NewFlagSet("logon-start", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	port := fs.Int("port", 9200, "gateway port")
	sessionID := fs.String("session-id", "", "optional logon session LUID override for isolated tests")
	if err := fs.Parse(args); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	data, err := RunLogonStart(*root, *port, *sessionID)
	if err != nil {
		out := map[string]any{"ok": false, "error": "logon_start_failed", "detail": err.Error()}
		for k, v := range data {
			out[k] = v
		}
		emitJSON(out)
		return 1
	}
	out := map[string]any{"ok": true}
	for k, v := range data {
		out[k] = v
	}
	emitJSON(out)
	return 0
}

func cmdTray(args []string) int {
	fs := flag.NewFlagSet("tray", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	port := fs.Int("port", 9200, "default gateway port")
	smokeExitMs := fs.Int("smoke-exit-ms", 0, "optional self-exit delay ms for non-interactive smoke tests")
	if err := fs.Parse(args); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	return RunTray(*root, *port, *smokeExitMs)
}

func cmdTrayQuit(args []string) int {
	fs := flag.NewFlagSet("tray-quit", flag.ContinueOnError)
	root := fs.String("root", "", "AtlasFabric data root")
	if err := fs.Parse(args); err != nil {
		emitJSON(map[string]any{"ok": false, "error": "invalid_args", "detail": err.Error()})
		return 2
	}
	if *root == "" {
		emitJSON(map[string]any{"ok": false, "error": "missing_root"})
		return 2
	}
	res, err := RunTrayQuit(*root)
	if err != nil {
		emitJSON(map[string]any{"ok": false, "error": "tray_quit_failed", "detail": err.Error()})
		return 1
	}
	emitJSON(res)
	return 0
}

func main() {
	if len(os.Args) < 2 {
		emitJSON(map[string]any{"ok": false, "error": "usage", "detail": "af-supervisor <version|run|ctl|autostart|logon-start|tray|tray-quit> ..."})
		os.Exit(2)
	}
	switch os.Args[1] {
	case "version":
		os.Exit(cmdVersion())
	case "run":
		os.Exit(cmdRun(os.Args[2:]))
	case "ctl":
		os.Exit(cmdCtl(os.Args[2:]))
	case "autostart":
		os.Exit(cmdAutostart(os.Args[2:]))
	case "logon-start":
		os.Exit(cmdLogonStart(os.Args[2:]))
	case "tray":
		os.Exit(cmdTray(os.Args[2:]))
	case "tray-quit":
		os.Exit(cmdTrayQuit(os.Args[2:]))
	default:
		emitJSON(map[string]any{"ok": false, "error": "unknown_subcommand", "detail": os.Args[1]})
		os.Exit(2)
	}
}
