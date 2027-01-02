package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

type SupervisorDaemon struct {
	root        string
	sid         string
	instanceID  string
	token       string
	proxyMode   string
	packageMan  string
	cfg         TimingConfig
	sm          *StateMachine
	logger      *RollingLogger
	mutexHandle uintptr
	jobHandle   uintptr
	pipeSrv     *WinPipeServer

	mu         sync.Mutex
	child      *ManagedChild
	childDone  chan struct{}
	childCode  int
	childGen   int
	stopping   bool
	shutdownCh chan struct{}
}

func NewSupervisorDaemon(root string, defaultPort int, proxyMode, pkgManifest string, cfg TimingConfig) (*SupervisorDaemon, error) {
	sid, err := GetCurrentUserSID()
	if err != nil {
		return nil, fmt.Errorf("get_sid_failed: %w", err)
	}
	for _, d := range []string{
		root,
		filepath.Join(root, "state"),
		filepath.Join(root, "logs"),
	} {
		if _, statErr := os.Stat(d); os.IsNotExist(statErr) {
			if err := os.MkdirAll(d, 0o700); err != nil {
				return nil, err
			}
			_ = RestrictPathACL(d, sid)
		}
	}

	mName := SupervisorMutexName(sid, root)
	hMutex, err := AcquireNamedMutex(mName, sid)
	if err != nil {
		return nil, fmt.Errorf("supervisor_mutex_busy: %w", err)
	}

	hJob, err := CreateKillOnCloseJob()
	if err != nil {
		ReleaseNamedMutex(hMutex)
		return nil, fmt.Errorf("create_job_failed: %w", err)
	}

	sm, err := NewStateMachine(SupervisorStatePath(root), sid, cfg, nil)
	if err != nil {
		CloseWinHandle(hJob)
		ReleaseNamedMutex(hMutex)
		return nil, err
	}
	if defaultPort > 0 && sm.Snapshot().Port <= 0 {
		sm.mu.Lock()
		sm.s.Port = defaultPort
		_ = sm.saveLocked()
		sm.mu.Unlock()
	}

	logger := NewRollingLogger(SupervisorLogPath(root), DefaultMaxLogBytes, DefaultMaxLogFiles, sid)
	d := &SupervisorDaemon{
		root:        root,
		sid:         sid,
		instanceID:  RandomHex(12),
		token:       RandomHex(32),
		proxyMode:   proxyMode,
		packageMan:  pkgManifest,
		cfg:         cfg,
		sm:          sm,
		logger:      logger,
		mutexHandle: hMutex,
		jobHandle:   hJob,
		shutdownCh:  make(chan struct{}),
	}

	// 启动对账：若上次宿主退出时状态为 running/starting/degraded，先按现场进程实况收敛
	d.reconcileOnBoot()

	engine := NewProtocolEngine(d.token, sid, d.instanceID, d.handleAction, nil)
	pipePath := SupervisorPipeName(sid, root)
	pipeSrv, err := NewWinPipeServer(pipePath, sid, engine)
	if err != nil {
		CloseWinHandle(hJob)
		ReleaseNamedMutex(hMutex)
		return nil, err
	}
	d.pipeSrv = pipeSrv

	if err := d.writeTokenFile(pipePath); err != nil {
		pipeSrv.Stop()
		CloseWinHandle(hJob)
		ReleaseNamedMutex(hMutex)
		return nil, err
	}

	d.logger.Log("info", "supervisor_started", "ok", d.sm.Snapshot().State, d.sm.Snapshot().LaunchGeneration, 0, "pipe="+pipePath)
	return d, nil
}

func (d *SupervisorDaemon) writeTokenFile(pipePath string) error {
	rec := SupervisorTokenRecord{
		ProtocolVersion:   SupervisorProtocolVersion,
		SupervisorVersion: SupervisorVersion,
		ControlToken:      d.token,
		PipeName:          pipePath,
		InstanceID:        d.instanceID,
		PID:               os.Getpid(),
		SID:               d.sid,
		Root:              NormalizeRootIdentity(d.root),
	}
	b, err := json.MarshalIndent(rec, "", "  ")
	if err != nil {
		return err
	}
	b = append(b, '\n')
	dst := SupervisorTokenPath(d.root)
	tmp := fmt.Sprintf("%s.%d.tmp", dst, os.Getpid())
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return err
	}
	_ = RestrictPathACL(tmp, d.sid)
	if err := os.Rename(tmp, dst); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	_ = RestrictPathACL(dst, d.sid)
	return nil
}

func (d *SupervisorDaemon) removeTokenFile() {
	p := SupervisorTokenPath(d.root)
	raw, err := os.ReadFile(p)
	if err != nil {
		return
	}
	var rec SupervisorTokenRecord
	if json.Unmarshal(raw, &rec) == nil && rec.InstanceID == d.instanceID {
		_ = os.Remove(p)
	}
}

func (d *SupervisorDaemon) reconcileOnBoot() {
	snap := d.sm.Snapshot()
	// failed / maintenance / recovery_required 跨宿主重启严格保留（AC-33a/c）
	if snap.State == StateFailed || snap.State == StateMaintenance || snap.State == StateRecoveryRequired {
		d.logger.Log("info", "reconcile_preserved", snap.State, snap.State, snap.LaunchGeneration, len(snap.FailureTimesUnix), "preserved_across_restart")
		return
	}
	// 若之前在跑或退避，检查记录 PID 是否仍存活（已被 Job 回收则归零）
	if snap.ChildPID > 0 {
		obs := InspectProcess(snap.ChildPID)
		if obs.State == "dead" {
			_ = d.sm.MarkStopped()
		}
	} else if snap.State == StateStarting || snap.State == StateRunning || snap.State == StateDegraded {
		_ = d.sm.MarkStopped()
	}
}

func (d *SupervisorDaemon) Run() {
	ticker := time.NewTicker(d.cfg.HealthInterval)
	backoffTicker := time.NewTicker(250 * time.Millisecond)
	defer ticker.Stop()
	defer backoffTicker.Stop()

	for {
		select {
		case <-d.shutdownCh:
			d.cleanup()
			return
		case <-backoffTicker.C:
			d.checkBackoffDue()
		case <-ticker.C:
			d.runHealthProbe()
		}
	}
}

func (d *SupervisorDaemon) cleanup() {
	if d.pipeSrv != nil {
		d.pipeSrv.Stop()
	}
	d.removeTokenFile()
	CloseWinHandle(d.jobHandle)
	ReleaseNamedMutex(d.mutexHandle)
}

func (d *SupervisorDaemon) buildStatusPayload() map[string]any {
	snap := d.sm.Snapshot()
	out := map[string]any{
		"supervisor_pid":       os.Getpid(),
		"supervisor_version":   SupervisorVersion,
		"protocol_version":     SupervisorProtocolVersion,
		"instance_id":          d.instanceID,
		"capabilities":         CurrentCapabilities(),
		"state":                snap.State,
		"desired":              snap.Desired,
		"port":                 snap.Port,
		"launch_generation":    snap.LaunchGeneration,
		"active_generation_id": snap.ActiveGenerationID,
		"running_version":      snap.RunningVersion,
		"child_pid":            snap.ChildPID,
		"child_creation_time":  snap.ChildCreationTime,
		"child_instance_id":    snap.ChildInstanceID,
		"health_fail_count":    snap.HealthFailCount,
		"backoff_level":        snap.BackoffLevel,
		"failure_window_count": len(snap.FailureTimesUnix),
		"next_retry_unix":      snap.NextRetryUnix,
		"last_error_code":      snap.LastErrorCode,
		"last_error_detail":    snap.LastErrorDetail,
		"maintenance_job_id":   snap.MaintenanceJobID,
		"session_stopped":      snap.SessionStopped,
		"stopped_session_id":   snap.StoppedSessionID,
		"root":                 d.root,
	}
	return out
}

func (d *SupervisorDaemon) handleAction(req PipeRequest) (map[string]any, string, string) {
	switch req.Action {
	case "status":
		return d.buildStatusPayload(), "", ""

	case "logs":
		limit := 50
		if v, ok := req.Params["lines"].(float64); ok && v > 0 {
			limit = int(v)
		}
		return map[string]any{
			"lines":    d.logger.Tail(limit),
			"log_path": SupervisorLogPath(d.root),
		}, "", ""

	case "start":
		port := d.sm.Snapshot().Port
		if v, ok := req.Params["port"].(float64); ok && int(v) > 0 {
			port = int(v)
		}
		if pm, ok := req.Params["proxy_mode"].(string); ok && pm != "" {
			d.proxyMode = pm
		}
		return d.doStart(port)

	case "stop":
		markSession := true
		if v, ok := req.Params["mark_session_stopped"].(bool); ok {
			markSession = v
		}
		allowForce := true
		if v, ok := req.Params["allow_force"].(bool); ok {
			allowForce = v
		}
		drainBudget := d.cfg.StopDrain
		if v, ok := req.Params["stop_timeout_ms"].(float64); ok && v >= 200 {
			drainBudget = time.Duration(v) * time.Millisecond
		}
		return d.doStop(markSession, drainBudget, allowForce)

	case "restart":
		port := d.sm.Snapshot().Port
		if v, ok := req.Params["port"].(float64); ok && int(v) > 0 {
			port = int(v)
		}
		drainBudget := d.cfg.StopDrain
		if v, ok := req.Params["stop_timeout_ms"].(float64); ok && v >= 200 {
			drainBudget = time.Duration(v) * time.Millisecond
		}
		if _, code, detail := d.doStop(false, drainBudget, false); code != "" {
			return d.buildStatusPayload(), code, detail
		}
		return d.doStart(port)

	case "reset":
		if err := d.sm.Reset(); err != nil {
			return d.buildStatusPayload(), "reset_rejected", err.Error()
		}
		d.logger.Log("info", "supervisor_reset", "ok", StateStopped, d.sm.Snapshot().LaunchGeneration, 0, "failure window cleared")
		return d.buildStatusPayload(), "", ""

	case "enter_maintenance":
		jobID, _ := req.Params["job_id"].(string)
		drainChild, _ := req.Params["drain_child"].(bool)
		if err := d.sm.EnterMaintenance(jobID); err != nil {
			return d.buildStatusPayload(), "maintenance_rejected", err.Error()
		}
		if drainChild {
			drainBudget := d.cfg.StopDrain
			if v, ok := req.Params["drain_timeout_ms"].(float64); ok && v >= 500 {
				drainBudget = time.Duration(v) * time.Millisecond
			}
			if err := d.stopChildPreservingState(drainBudget); err != nil {
				return d.buildStatusPayload(), "maintenance_drain_failed", err.Error()
			}
		}
		d.logger.Log("info", "enter_maintenance", jobID, StateMaintenance, d.sm.Snapshot().LaunchGeneration, 0, fmt.Sprintf("drain_child=%v", drainChild))
		return d.buildStatusPayload(), "", ""

	case "switch_generation":
		jobID, _ := req.Params["job_id"].(string)
		genID, _ := req.Params["generation_id"].(string)
		var targetAct *ActiveGeneration
		var err error
		if genID != "" {
			targetAct, err = ResolveGenerationByID(d.root, genID)
		} else {
			targetAct, err = ResolveActiveGeneration(d.root)
		}
		if err != nil {
			return d.buildStatusPayload(), "generation_invalid", err.Error()
		}
		snap := d.sm.Snapshot()
		if snap.State != StateMaintenance || snap.MaintenanceJobID != jobID {
			return d.buildStatusPayload(), "maintenance_required", fmt.Sprintf("switch_generation 仅允许已授权维护任务（state=%s）", snap.State)
		}
		// 若已有同代健康子进程在跑，幂等复用，不重复拉起（AC-35c）
		d.mu.Lock()
		curChild := d.child
		d.mu.Unlock()
		if curChild != nil && snap.ActiveGenerationID == targetAct.ID && ProbeLocalHealthz(snap.Port, 2*time.Second) == nil {
			return d.buildStatusPayload(), "", ""
		}
		if err := d.stopChildPreservingState(d.cfg.StopDrain); err != nil {
			return d.buildStatusPayload(), "switch_stop_old_failed", err.Error()
		}
		gen, err := d.sm.SwitchGeneration(jobID, targetAct.ID)
		if err != nil {
			return d.buildStatusPayload(), "switch_state_rejected", err.Error()
		}
		port := d.sm.Snapshot().Port
		if v, ok := req.Params["port"].(float64); ok && int(v) > 0 {
			port = int(v)
		}
		if err := d.launchChildForGeneration(gen, port, targetAct); err != nil {
			return d.buildStatusPayload(), "switch_launch_failed", err.Error()
		}
		d.logger.Log("info", "switch_generation", jobID, StateMaintenance, gen, d.sm.Snapshot().ChildPID, "gen_id="+targetAct.ID)
		return d.buildStatusPayload(), "", ""

	case "exit_maintenance":
		jobID, _ := req.Params["job_id"].(string)
		enterRecovery, _ := req.Params["recovery_required"].(bool)
		genID := ""
		if act, err := ResolveActiveGeneration(d.root); err == nil {
			genID = act.ID
		}
		d.mu.Lock()
		hasChild := d.child != nil
		d.mu.Unlock()
		snapBefore := d.sm.Snapshot()
		childAliveOnGen := hasChild && (genID == "" || snapBefore.ActiveGenerationID == genID)
		shouldStart, shouldStopChild, gen, err := d.sm.ExitMaintenanceWithChild(jobID, genID, enterRecovery, childAliveOnGen)
		if err != nil {
			return d.buildStatusPayload(), "maintenance_exit_rejected", err.Error()
		}
		if shouldStopChild || (enterRecovery && hasChild) {
			_ = d.stopChildPreservingState(d.cfg.StopDrain)
			_ = d.sm.MarkStopped()
		}
		d.logger.Log("info", "exit_maintenance", jobID, d.sm.Snapshot().State, gen, 0, fmt.Sprintf("start=%v stop=%v recovery=%v", shouldStart, shouldStopChild, enterRecovery))
		if shouldStart {
			if err := d.launchChildAndWait(gen, d.sm.Snapshot().Port); err != nil {
				return d.buildStatusPayload(), "start_after_maintenance_failed", err.Error()
			}
		}
		return d.buildStatusPayload(), "", ""

	case "shutdown":
		snap := d.sm.Snapshot()
		if snap.State == StateMaintenance {
			return d.buildStatusPayload(), "shutdown_blocked_in_maintenance", "维护任务进行中，禁止关闭宿主"
		}
		d.mu.Lock()
		hasChild := d.child != nil
		d.mu.Unlock()
		if hasChild || snap.State == StateRunning || snap.State == StateStarting || snap.State == StateDegraded {
			return d.buildStatusPayload(), "shutdown_blocked_child_active", "请先停止网关子进程后再关闭宿主"
		}
		d.logger.Log("info", "supervisor_shutdown", "requested", snap.State, snap.LaunchGeneration, 0, "")
		go func() {
			time.Sleep(150 * time.Millisecond)
			select {
			case <-d.shutdownCh:
			default:
				close(d.shutdownCh)
			}
		}()
		return map[string]any{"shutting_down": true, "instance_id": d.instanceID}, "", ""
	}
	return nil, "unknown_action", req.Action
}

func (d *SupervisorDaemon) doStart(port int) (map[string]any, string, string) {
	act, err := ResolveActiveGeneration(d.root)
	if err != nil {
		return d.buildStatusPayload(), "runtime_not_ready", err.Error()
	}
	// 若已运行则拒绝重复拉起并返回当前运行态（CLI 映射 exit 4，确保同根双启/并发双会话恒最多一代实例）
	d.mu.Lock()
	alreadyChild := d.child != nil
	d.mu.Unlock()
	snap := d.sm.Snapshot()
	if alreadyChild && (snap.State == StateRunning || snap.State == StateStarting || snap.State == StateDegraded) {
		return d.buildStatusPayload(), "already_running", fmt.Sprintf("已有受管网关运行中（pid=%d，gen=%d）", snap.ChildPID, snap.LaunchGeneration)
	}

	gen, err := d.sm.RequestStart(port, act.ID)
	if err != nil {
		return d.buildStatusPayload(), "start_rejected", err.Error()
	}
	if err := d.launchChildAndWait(gen, port); err != nil {
		errCode := "start_failed"
		if strings.Contains(err.Error(), "exit=3") {
			errCode = "port_conflict"
		} else if strings.Contains(err.Error(), "exit=4") {
			errCode = "lock_busy"
		} else if strings.Contains(err.Error(), "exit=2") {
			errCode = "config_error"
		}
		return d.buildStatusPayload(), errCode, err.Error()
	}
	return d.buildStatusPayload(), "", ""
}

func (d *SupervisorDaemon) sanitizedChildEnv(gwDir string) []string {
	skip := map[string]bool{
		"PYTHONHOME":                    true,
		"PYTHONSTARTUP":                 true,
		"PYTHONUSERBASE":                true,
		"PYTHONCASEOK":                  true,
		"PYTHONLEGACYWINDOWSFSENCODING": true,
		"PYTHONPATH":                    true,
		"PYTHONSAFEPATH":                true,
		"PYTHONNOUSERSITE":              true,
		"PYTHONUTF8":                    true,
		"PYTHONIOENCODING":              true,
	}
	var out []string
	for _, kv := range os.Environ() {
		k := kv
		if idx := strings.IndexByte(kv, '='); idx >= 0 {
			k = strings.ToUpper(kv[:idx])
		}
		if skip[k] {
			continue
		}
		out = append(out, kv)
	}
	out = append(out,
		"PYTHONPATH="+gwDir,
		"PYTHONSAFEPATH=1",
		"PYTHONNOUSERSITE=1",
		"PYTHONUTF8=1",
		"PYTHONIOENCODING=utf-8",
	)
	if d.packageMan != "" {
		out = append(out, "ATLASFABRIC_PACKAGE_MANIFEST="+d.packageMan)
	}
	return out
}

func (d *SupervisorDaemon) launchChildAndWait(gen int, port int) error {
	act, err := ResolveActiveGeneration(d.root)
	if err != nil {
		_, _, _ = d.sm.OnChildExit(2, "runtime_not_ready", err.Error())
		return err
	}
	return d.launchChildForGeneration(gen, port, act)
}

func (d *SupervisorDaemon) launchChildForGeneration(gen int, port int, act *ActiveGeneration) error {
	args := []string{
		"-m", "atlasfabric_gateway",
		"--root", d.root,
		"--host", "127.0.0.1",
		"--port", fmt.Sprintf("%d", port),
		"--console", act.ConsolePath,
		"--generation-id", act.ID,
	}
	if d.proxyMode != "" {
		args = append(args, "--proxy-mode", d.proxyMode)
	}
	logPath := filepath.Join(d.root, "logs", "gateway.log")
	child, err := SpawnChildInJob(d.jobHandle, act.PythonPath, args, d.sanitizedChildEnv(act.GatewayDir), logPath, d.sid)
	if err != nil {
		reason := "spawn_failed"
		if strings.Contains(err.Error(), "job_assign_failed") {
			reason = "job_assign_failed"
		}
		_, _, _ = d.sm.OnChildExit(4, reason, err.Error())
		d.logger.Log("error", "child_spawn_failed", reason, d.sm.Snapshot().State, gen, 0, err.Error())
		return err
	}

	doneCh := make(chan struct{})
	d.mu.Lock()
	d.child = child
	d.childDone = doneCh
	d.childGen = gen
	d.mu.Unlock()
	d.logger.Log("info", "child_spawned", "starting", d.sm.Snapshot().State, gen, child.PID, "gen_id="+act.ID)

	// 单一属主 goroutine 等待子进程退出并关闭句柄（杜绝并发 CloseHandle 竞态）
	go func(c *ManagedChild, done chan struct{}, launchGen int) {
		code := c.Wait()
		d.onChildProcessExited(c, done, launchGen, code)
	}(child, doneCh, gen)

	// 启动宽限内等待 /healthz + Gateway 受保护命名管道身份核验通过
	deadline := time.Now().Add(d.cfg.StartGrace)
	for time.Now().Before(deadline) {
		select {
		case <-doneCh:
			d.mu.Lock()
			ec := d.childCode
			d.mu.Unlock()
			return fmt.Errorf("gateway_exited_during_start:exit=%d", ec)
		default:
		}
		if err := ProbeLocalHealthz(port, 1*time.Second); err == nil {
			if pSt, err := CallGatewayPipe(d.root, "status", nil, 2*time.Second); err == nil {
				pPID, _ := pSt["pid"].(float64)
				pCT, _ := pSt["creation_time"].(string)
				pInst, _ := pSt["instance_id"].(string)
				pVer, _ := pSt["version"].(string)
				if int(pPID) == child.PID && pCT == child.CreationTime {
					_ = d.sm.OnChildHealthy(child.PID, child.CreationTime, pInst, pVer, act.ID)
					d.writeManagedLauncherJSON(child, port, pInst, act.ID, pVer)
					d.logger.Log("info", "child_healthy", d.sm.Snapshot().State, d.sm.Snapshot().State, gen, child.PID, "ver="+pVer)
					return nil
				}
			}
		}
		time.Sleep(250 * time.Millisecond)
	}

	// 启动宽限超时：受控终止已归属子进程
	_ = TerminateVerified(child.PID, ProcessInfo{
		PID:          child.PID,
		CreationTime: child.CreationTime,
		SID:          child.SID,
		ExePath:      child.ExePath,
	})
	select {
	case <-doneCh:
	case <-time.After(5 * time.Second):
	}
	return fmt.Errorf("gateway_start_timeout_%ds", int(d.cfg.StartGrace.Seconds()))
}

// stopChildPreservingState cleanly drains and stops the current gateway child WITHOUT altering Desired or leaving StateMaintenance.
func (d *SupervisorDaemon) stopChildPreservingState(drainBudget time.Duration) error {
	if drainBudget <= 0 {
		drainBudget = d.cfg.StopDrain
	}
	d.mu.Lock()
	c := d.child
	doneCh := d.childDone
	d.mu.Unlock()
	if c == nil || doneCh == nil {
		return nil
	}
	_, _ = CallGatewayPipe(d.root, "drain", map[string]any{"wait_ms": 2000}, 4*time.Second)
	_, _ = CallGatewayPipe(d.root, "shutdown", map[string]any{"drain_timeout_s": drainBudget.Seconds()}, 5*time.Second)
	select {
	case <-doneCh:
	case <-time.After(drainBudget):
		if err := TerminateVerified(c.PID, ProcessInfo{
			PID:          c.PID,
			CreationTime: c.CreationTime,
			SID:          c.SID,
			ExePath:      c.ExePath,
		}); err != nil {
			return err
		}
		select {
		case <-doneCh:
		case <-time.After(5 * time.Second):
		}
	}
	port := d.sm.Snapshot().Port
	portDeadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(portDeadline) && PortListening(port) {
		time.Sleep(150 * time.Millisecond)
	}
	_ = os.Remove(filepath.Join(d.root, "launcher.json"))
	return nil
}

func (d *SupervisorDaemon) writeManagedLauncherJSON(c *ManagedChild, port int, instID, genID, ver string) {
	lockTok := ""
	if raw, err := os.ReadFile(filepath.Join(d.root, "gateway.lock")); err == nil {
		var lk map[string]any
		if json.Unmarshal(raw, &lk) == nil {
			lockTok, _ = lk["token"].(string)
		}
	}
	rec := map[string]any{
		"pid":                    c.PID,
		"creation_time":          c.CreationTime,
		"sid":                    c.SID,
		"exe_path":               c.ExePath,
		"instance_id":            instID,
		"generation_id":          genID,
		"token":                  lockTok,
		"port":                   port,
		"root":                   d.root,
		"version":                ver,
		"managed_by":             "supervisor",
		"supervisor_pid":         os.Getpid(),
		"supervisor_instance_id": d.instanceID,
		"started_at":             time.Now().UTC().Format(time.RFC3339),
	}
	b, err := json.MarshalIndent(rec, "", "  ")
	if err != nil {
		return
	}
	b = append(b, '\n')
	dst := filepath.Join(d.root, "launcher.json")
	tmp := fmt.Sprintf("%s.%d.tmp", dst, os.Getpid())
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return
	}
	_ = RestrictPathACL(tmp, d.sid)
	if os.Rename(tmp, dst) == nil {
		_ = RestrictPathACL(dst, d.sid)
	} else {
		_ = os.Remove(tmp)
	}
}

func (d *SupervisorDaemon) onChildProcessExited(c *ManagedChild, done chan struct{}, launchGen int, exitCode int) {
	d.mu.Lock()
	d.childCode = exitCode
	if d.child == c {
		d.child = nil
		d.childDone = nil
	}
	d.mu.Unlock()
	c.Close()
	close(done)

	reason := fmt.Sprintf("exit_%d", exitCode)
	if exitCode == 2 {
		reason = "config_error"
	} else if exitCode == 3 {
		reason = "port_conflict"
	} else if exitCode == 4 {
		reason = "lock_or_permission_conflict"
	}
	nextState, delay, _ := d.sm.OnChildExit(exitCode, reason, fmt.Sprintf("launch_gen=%d exit=%d", launchGen, exitCode))
	d.logger.Log("warn", "child_exited", reason, nextState, launchGen, exitCode, fmt.Sprintf("retry_in=%s", delay))
}

func (d *SupervisorDaemon) checkBackoffDue() {
	snap := d.sm.Snapshot()
	if snap.State != StateBackoff {
		return
	}
	d.mu.Lock()
	hasChild := d.child != nil
	d.mu.Unlock()
	if hasChild {
		return
	}
	act, err := ResolveActiveGeneration(d.root)
	if err != nil {
		return
	}
	shouldStart, gen, err := d.sm.TryTriggerBackoffStart(act.ID)
	if err != nil || !shouldStart {
		return
	}
	d.logger.Log("info", "backoff_restart", "retry_due", StateStarting, gen, snap.BackoffLevel, "")
	go func() {
		_ = d.launchChildAndWait(gen, snap.Port)
	}()
}

func (d *SupervisorDaemon) runHealthProbe() {
	snap := d.sm.Snapshot()
	if snap.State != StateRunning && snap.State != StateDegraded {
		return
	}
	d.mu.Lock()
	c := d.child
	d.mu.Unlock()
	if c == nil {
		return
	}
	// 先核实本机进程与命名管道，再测本机 /healthz（绝不因单次 HTTP 超时强杀进程）
	obs := InspectProcess(c.PID)
	if obs.State != "alive" {
		return // 退出由 Wait goroutine 处理
	}
	if err := ProbeLocalHealthz(snap.Port, d.cfg.HealthTimeout); err != nil {
		entered, _ := d.sm.OnHealthProbeFailure(err.Error())
		if entered {
			d.logger.Log("warn", "health_degraded", "consecutive_failures", StateDegraded, snap.LaunchGeneration, HealthFailureThreshold, err.Error())
		}
		return
	}
	// 恢复或持续健康：刷新健康时长（连续健康 10 分钟清退避级别）
	wasDegraded := snap.State == StateDegraded
	_ = d.sm.OnChildHealthy(c.PID, c.CreationTime, snap.ChildInstanceID, snap.RunningVersion, snap.ActiveGenerationID)
	if wasDegraded {
		d.logger.Log("info", "health_recovered", "ok", StateRunning, snap.LaunchGeneration, c.PID, "kept_same_instance")
	}
}

func (d *SupervisorDaemon) doStop(markSession bool, drainBudget time.Duration, allowForce bool) (map[string]any, string, string) {
	if drainBudget <= 0 {
		drainBudget = d.cfg.StopDrain
	}
	d.mu.Lock()
	c := d.child
	doneCh := d.childDone
	d.mu.Unlock()

	// 非强杀停机（如 restart）：先验证排空，若在途请求未在预算内排空则保留原进程与 desired=running（AC-32d）
	if !allowForce && c != nil && doneCh != nil {
		drainDeadline := time.Now().Add(drainBudget)
		for {
			rem := time.Until(drainDeadline)
			slice := rem
			if slice > 2*time.Second {
				slice = 2 * time.Second
			}
			if slice < 100*time.Millisecond {
				slice = 100 * time.Millisecond
			}
			dr, err := CallGatewayPipe(d.root, "drain", map[string]any{"wait_ms": int(slice.Milliseconds())}, slice+3*time.Second)
			if err != nil {
				return d.buildStatusPayload(), "drain_failed", err.Error()
			}
			inFlight, _ := dr["in_flight"].(float64)
			drained, _ := dr["drained"].(bool)
			if drained || int(inFlight) == 0 {
				break
			}
			if time.Now().After(drainDeadline) {
				return d.buildStatusPayload(), "stop_timeout", fmt.Sprintf("优雅排空超时（%dms 内仍有 %d 个在途请求）", drainBudget.Milliseconds(), int(inFlight))
			}
			time.Sleep(100 * time.Millisecond)
		}
	}

	sessID, _ := GetLogonSessionID()
	inMaint, err := d.sm.RequestStop(markSession, sessID)
	if err != nil {
		return d.buildStatusPayload(), "stop_state_error", err.Error()
	}
	if inMaint {
		d.logger.Log("info", "stop_recorded_in_maintenance", "desired_stopped", StateMaintenance, d.sm.Snapshot().LaunchGeneration, 0, "")
		return d.buildStatusPayload(), "", ""
	}

	if c == nil || doneCh == nil {
		_ = d.sm.MarkStopped()
		_ = os.Remove(filepath.Join(d.root, "launcher.json"))
		d.logger.Log("info", "stop_completed", "already_stopped", StateStopped, d.sm.Snapshot().LaunchGeneration, 0, "")
		return d.buildStatusPayload(), "", ""
	}

	if allowForce {
		_, _ = CallGatewayPipe(d.root, "drain", map[string]any{"wait_ms": 2000}, 4*time.Second)
	}
	_, _ = CallGatewayPipe(d.root, "shutdown", map[string]any{"drain_timeout_s": drainBudget.Seconds()}, 5*time.Second)

	waitLimit := drainBudget
	if !allowForce && waitLimit < 3*time.Second {
		waitLimit = 3 * time.Second
	}
	exited := false
	select {
	case <-doneCh:
		exited = true
	case <-time.After(waitLimit):
		exited = false
	}
	if !exited {
		if !allowForce {
			return d.buildStatusPayload(), "stop_timeout", fmt.Sprintf("优雅停机超时（%dms 内未退出）", waitLimit.Milliseconds())
		}
		// 超时后仅对已证明归属的子进程执行受控清理
		if err := TerminateVerified(c.PID, ProcessInfo{
			PID:          c.PID,
			CreationTime: c.CreationTime,
			SID:          c.SID,
			ExePath:      c.ExePath,
		}); err != nil {
			return d.buildStatusPayload(), "stop_terminate_failed", err.Error()
		}
		select {
		case <-doneCh:
		case <-time.After(5 * time.Second):
		}
	}

	// 等待端口释放
	port := d.sm.Snapshot().Port
	portDeadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(portDeadline) && PortListening(port) {
		time.Sleep(150 * time.Millisecond)
	}
	_ = os.Remove(filepath.Join(d.root, "launcher.json"))
	_ = d.sm.MarkStopped()
	d.logger.Log("info", "stop_completed", "stopped", d.sm.Snapshot().State, d.sm.Snapshot().LaunchGeneration, 0, "")
	return d.buildStatusPayload(), "", ""
}
