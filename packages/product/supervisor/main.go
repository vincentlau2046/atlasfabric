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

func main() {
	if len(os.Args) < 2 {
		emitJSON(map[string]any{"ok": false, "error": "usage", "detail": "af-supervisor <version|run|ctl> ..."})
		os.Exit(2)
	}
	switch os.Args[1] {
	case "version":
		os.Exit(cmdVersion())
	case "run":
		os.Exit(cmdRun(os.Args[2:]))
	case "ctl":
		os.Exit(cmdCtl(os.Args[2:]))
	default:
		emitJSON(map[string]any{"ok": false, "error": "unknown_subcommand", "detail": os.Args[1]})
		os.Exit(2)
	}
}
