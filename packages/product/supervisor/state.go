package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"time"
)

const (
	StateStopped          = "stopped"
	StateStarting         = "starting"
	StateRunning          = "running"
	StateDegraded         = "degraded"
	StateBackoff          = "backoff"
	StateMaintenance      = "maintenance"
	StateFailed           = "failed"
	StateRecoveryRequired = "recovery_required"

	DesiredStopped = "stopped"
	DesiredRunning = "running"

	HealthFailureThreshold = 3
	MaxRestartsInWindow    = 5
)

var DefaultBackoffSteps = []time.Duration{
	1 * time.Second,
	2 * time.Second,
	4 * time.Second,
	8 * time.Second,
	16 * time.Second,
}

type TimingConfig struct {
	BackoffSteps      []time.Duration
	FailureWindow     time.Duration // default 5 min
	HealthyClearAfter time.Duration // default 10 min
	HealthInterval    time.Duration // default 10s
	HealthTimeout     time.Duration // default 3s
	StartGrace        time.Duration // default 30s
	StopDrain         time.Duration // default 30s
}

func DefaultTimingConfig() TimingConfig {
	steps := make([]time.Duration, len(DefaultBackoffSteps))
	copy(steps, DefaultBackoffSteps)
	return TimingConfig{
		BackoffSteps:      steps,
		FailureWindow:     5 * time.Minute,
		HealthyClearAfter: 10 * time.Minute,
		HealthInterval:    10 * time.Second,
		HealthTimeout:     3 * time.Second,
		StartGrace:        30 * time.Second,
		StopDrain:         30 * time.Second,
	}
}

type Clock interface {
	Now() time.Time
}

type realClock struct{}

func (realClock) Now() time.Time { return time.Now() }

// PersistedState is atomically stored in <root>/state/supervisor-state.json.
// Restarting the supervisor process never clears failure windows or maintenance locks.
type PersistedState struct {
	SchemaVersion      int     `json:"schema_version"`
	State              string  `json:"state"`
	Desired            string  `json:"desired"`
	Port               int     `json:"port"`
	LaunchGeneration   int     `json:"launch_generation"`
	ActiveGenerationID string  `json:"active_generation_id,omitempty"`
	RunningVersion     string  `json:"running_version,omitempty"`
	ChildPID           int     `json:"child_pid,omitempty"`
	ChildCreationTime  string  `json:"child_creation_time,omitempty"`
	ChildInstanceID    string  `json:"child_instance_id,omitempty"`
	HealthFailCount    int     `json:"health_fail_count"`
	BackoffLevel       int     `json:"backoff_level"`
	FailureTimesUnix   []int64 `json:"failure_times_unix,omitempty"`
	NextRetryUnix      int64   `json:"next_retry_unix,omitempty"`
	HealthySinceUnix   int64   `json:"healthy_since_unix,omitempty"`
	LastErrorCode      string  `json:"last_error_code,omitempty"`
	LastErrorDetail    string  `json:"last_error_detail,omitempty"`
	MaintenanceJobID   string  `json:"maintenance_job_id,omitempty"`
	SessionStopped     bool    `json:"session_stopped"`
	StoppedSessionID   string  `json:"stopped_session_id,omitempty"`
	UpdatedAt          string  `json:"updated_at"`
}

type StateMachine struct {
	mu           sync.Mutex
	statePath    string
	sid          string
	cfg          TimingConfig
	clock        Clock
	s            PersistedState
	nextRetryAt  time.Time
	healthySince time.Time
}

func NewStateMachine(statePath, sid string, cfg TimingConfig, clock Clock) (*StateMachine, error) {
	if clock == nil {
		clock = realClock{}
	}
	if len(cfg.BackoffSteps) == 0 {
		cfg.BackoffSteps = DefaultBackoffSteps
	}
	if cfg.FailureWindow <= 0 {
		cfg.FailureWindow = 5 * time.Minute
	}
	if cfg.HealthyClearAfter <= 0 {
		cfg.HealthyClearAfter = 10 * time.Minute
	}
	sm := &StateMachine{
		statePath: statePath,
		sid:       sid,
		cfg:       cfg,
		clock:     clock,
		s: PersistedState{
			SchemaVersion: 1,
			State:         StateStopped,
			Desired:       DesiredStopped,
			Port:          9200,
		},
	}
	if err := sm.load(); err != nil {
		return nil, err
	}
	return sm, nil
}

func (sm *StateMachine) load() error {
	if sm.statePath == "" {
		return nil
	}
	raw, err := os.ReadFile(sm.statePath)
	if err != nil {
		if os.IsNotExist(err) {
			return nil
		}
		return err
	}
	var loaded PersistedState
	if err := json.Unmarshal(raw, &loaded); err != nil {
		return fmt.Errorf("supervisor state corrupted: %w", err)
	}
	if loaded.State == "" {
		loaded.State = StateStopped
	}
	if loaded.Desired == "" {
		loaded.Desired = DesiredStopped
	}
	if loaded.Port <= 0 {
		loaded.Port = 9200
	}
	// On supervisor restart, preserve failed / maintenance / recovery_required verbatim;
	// if previously starting/running/degraded without active managed child handle yet,
	// caller reconciles live process before transitioning.
	sm.s = loaded
	if loaded.NextRetryUnix > 0 {
		sm.nextRetryAt = time.Unix(loaded.NextRetryUnix, 0)
	}
	if loaded.HealthySinceUnix > 0 {
		sm.healthySince = time.Unix(loaded.HealthySinceUnix, 0)
	}
	return nil
}

func (sm *StateMachine) saveLocked() error {
	sm.s.UpdatedAt = sm.clock.Now().UTC().Format(time.RFC3339)
	if sm.statePath == "" {
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(sm.statePath), 0o700); err != nil {
		return err
	}
	data, err := json.MarshalIndent(sm.s, "", "  ")
	if err != nil {
		return err
	}
	data = append(data, '\n')
	tmp := fmt.Sprintf("%s.%d.tmp", sm.statePath, os.Getpid())
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		return err
	}
	if sm.sid != "" {
		_ = RestrictPathACL(tmp, sm.sid)
	}
	if err := os.Rename(tmp, sm.statePath); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	if sm.sid != "" {
		_ = RestrictPathACL(sm.statePath, sm.sid)
	}
	return nil
}

func (sm *StateMachine) Snapshot() PersistedState {
	sm.mu.Lock()
	defer sm.mu.Unlock()
	cp := sm.s
	if sm.s.FailureTimesUnix != nil {
		cp.FailureTimesUnix = append([]int64(nil), sm.s.FailureTimesUnix...)
	}
	return cp
}

// RequestStart handles an explicit user start.
func (sm *StateMachine) RequestStart(port int, activeGenID string) (int, error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	switch sm.s.State {
	case StateMaintenance:
		return 0, errors.New("in_maintenance: 维护期禁止普通启动")
	case StateRecoveryRequired:
		return 0, errors.New("recovery_required: 需人工恢复，禁止自动或普通启动")
	case StateFailed:
		return 0, errors.New("failed_requires_reset: 处于失败锁定态，请先执行 atlasfabric supervisor reset")
	case StateRunning, StateStarting, StateDegraded:
		return sm.s.LaunchGeneration, nil
	}
	if port > 0 {
		sm.s.Port = port
	}
	sm.s.Desired = DesiredRunning
	sm.s.SessionStopped = false
	sm.s.StoppedSessionID = ""
	sm.s.State = StateStarting
	sm.s.ActiveGenerationID = activeGenID
	sm.s.LaunchGeneration++
	sm.s.HealthFailCount = 0
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	sm.s.LastErrorCode = ""
	sm.s.LastErrorDetail = ""
	if err := sm.saveLocked(); err != nil {
		return 0, err
	}
	return sm.s.LaunchGeneration, nil
}

// OnChildHealthy registers verified child identity and transitions starting/degraded -> running.
func (sm *StateMachine) OnChildHealthy(pid int, creationTime, instanceID, version, genID string) error {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	now := sm.clock.Now()
	if sm.s.State == StateMaintenance {
		// 维护期（WIN5 switch_generation 验证期）：登记子进程身份但保持 StateMaintenance，不提前交还普通自动重启权
		sm.s.ChildPID = pid
		sm.s.ChildCreationTime = creationTime
		sm.s.ChildInstanceID = instanceID
		sm.s.RunningVersion = version
		if genID != "" {
			sm.s.ActiveGenerationID = genID
		}
		sm.s.HealthFailCount = 0
		return sm.saveLocked()
	}
	if sm.s.State == StateStarting || sm.s.State == StateDegraded || sm.s.State == StateRunning {
		wasNotRunning := sm.s.State != StateRunning
		sm.s.State = StateRunning
		sm.s.ChildPID = pid
		sm.s.ChildCreationTime = creationTime
		sm.s.ChildInstanceID = instanceID
		sm.s.RunningVersion = version
		if genID != "" {
			sm.s.ActiveGenerationID = genID
		}
		sm.s.HealthFailCount = 0
		if wasNotRunning || sm.healthySince.IsZero() {
			sm.healthySince = now
			sm.s.HealthySinceUnix = now.Unix()
		} else if now.Sub(sm.healthySince) >= sm.cfg.HealthyClearAfter && (sm.s.BackoffLevel > 0 || len(sm.s.FailureTimesUnix) > 0) {
			// 连续健康 10 分钟清除退避级别与故障窗口
			sm.s.BackoffLevel = 0
			sm.s.FailureTimesUnix = nil
		}
		return sm.saveLocked()
	}
	return nil
}

// OnHealthProbeFailure records a local health check failure; 3 consecutive failures -> degraded (never kills!).
func (sm *StateMachine) OnHealthProbeFailure(reason string) (enteredDegraded bool, err error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if sm.s.State != StateRunning && sm.s.State != StateDegraded {
		return false, nil
	}
	sm.s.HealthFailCount++
	sm.healthySince = time.Time{}
	sm.s.HealthySinceUnix = 0
	if sm.s.HealthFailCount >= HealthFailureThreshold && sm.s.State == StateRunning {
		sm.s.State = StateDegraded
		sm.s.LastErrorCode = "health_degraded"
		sm.s.LastErrorDetail = RedactText(reason)
		enteredDegraded = true
	}
	return enteredDegraded, sm.saveLocked()
}

// RequestStop persists desired=stopped FIRST, cancels any retry/backoff, and respects maintenance.
// markSessionStopped records the exact logon session LUID so retrying the logon task within
// the SAME logon session never overrides user stop, while a fresh logon session does start (AC-34d).
func (sm *StateMachine) RequestStop(markSessionStopped bool, sessionID string) (inMaintenance bool, err error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	sm.s.Desired = DesiredStopped
	if markSessionStopped {
		sm.s.SessionStopped = true
		sm.s.StoppedSessionID = sessionID
	}
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}

	if sm.s.State == StateMaintenance {
		// 维护期用户 stop 仅登记 desired=stopped 并通知事务，不擅自中止文件切换
		return true, sm.saveLocked()
	}
	if sm.s.State == StateBackoff {
		sm.s.State = StateStopped
	}
	return false, sm.saveLocked()
}

// ShouldLogonStart evaluates whether a Task Scheduler LogonTrigger firing in currentSessionID
// is allowed to start the gateway (AC-34d):
//   - maintenance / failed / recovery_required take absolute priority and block autostart;
//   - a user stop in the SAME logon session suppresses retries in that same session;
//   - a genuinely NEW logon session (different LUID) is allowed to start when autostart is enabled.
func (sm *StateMachine) ShouldLogonStart(currentSessionID string) (bool, string) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	switch sm.s.State {
	case StateMaintenance:
		return false, "blocked_by_maintenance"
	case StateFailed:
		return false, "blocked_by_failed"
	case StateRecoveryRequired:
		return false, "blocked_by_recovery_required"
	}
	if sm.s.SessionStopped {
		if sm.s.StoppedSessionID == "" || currentSessionID == "" || sm.s.StoppedSessionID == currentSessionID {
			return false, "suppressed_by_same_session_stop"
		}
	}
	return true, "ok"
}

// MarkStopped finalizes transition to stopped after verifying child exit & port/lock release.
func (sm *StateMachine) MarkStopped() error {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	sm.s.ChildPID = 0
	sm.s.ChildCreationTime = ""
	sm.s.ChildInstanceID = ""
	sm.s.HealthFailCount = 0
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	sm.healthySince = time.Time{}
	sm.s.HealthySinceUnix = 0
	if sm.s.State != StateMaintenance && sm.s.State != StateRecoveryRequired && sm.s.State != StateFailed {
		sm.s.State = StateStopped
	}
	return sm.saveLocked()
}

// OnChildExit processes an unexpected child exit or startup failure.
// Returns (nextState, retryDelay).
func (sm *StateMachine) OnChildExit(exitCode int, reasonCode, detail string) (string, time.Duration, error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	sm.s.ChildPID = 0
	sm.s.ChildCreationTime = ""
	sm.s.ChildInstanceID = ""
	sm.s.HealthFailCount = 0
	sm.healthySince = time.Time{}
	sm.s.HealthySinceUnix = 0

	// 维护期 / 人工恢复期 / 已锁定失败态中断网关：绝不改写状态且普通恢复次数为 0（AC-33c / AC-35）
	if sm.s.State == StateMaintenance || sm.s.State == StateRecoveryRequired || sm.s.State == StateFailed {
		sm.s.NextRetryUnix = 0
		sm.nextRetryAt = time.Time{}
		return sm.s.State, 0, sm.saveLocked()
	}
	// 用户显式停止与异常退出竞态以已持久化的 desired=stopped 为准
	if sm.s.Desired == DesiredStopped {
		sm.s.State = StateStopped
		sm.s.NextRetryUnix = 0
		sm.nextRetryAt = time.Time{}
		return StateStopped, 0, sm.saveLocked()
	}

	// 不可自动恢复类错误（配置错 exit 2、端口冲突 exit 3、锁/权限错 exit 4）直接进入 failed，零重试
	if exitCode == 2 || exitCode == 3 || exitCode == 4 || reasonCode == "config_error" || reasonCode == "port_conflict" || reasonCode == "permission_denied" || reasonCode == "job_assign_failed" {
		sm.s.State = StateFailed
		sm.s.LastErrorCode = reasonCode
		if sm.s.LastErrorCode == "" {
			sm.s.LastErrorCode = fmt.Sprintf("non_retryable_exit_%d", exitCode)
		}
		sm.s.LastErrorDetail = RedactText(detail)
		sm.s.NextRetryUnix = 0
		sm.nextRetryAt = time.Time{}
		return StateFailed, 0, sm.saveLocked()
	}

	now := sm.clock.Now()
	cutoff := now.Add(-sm.cfg.FailureWindow).Unix()
	pruned := make([]int64, 0, len(sm.s.FailureTimesUnix)+1)
	for _, ts := range sm.s.FailureTimesUnix {
		if ts >= cutoff {
			pruned = append(pruned, ts)
		}
	}
	pruned = append(pruned, now.Unix())
	sm.s.FailureTimesUnix = pruned
	sm.s.LastErrorCode = reasonCode
	if sm.s.LastErrorCode == "" {
		sm.s.LastErrorCode = fmt.Sprintf("child_exit_%d", exitCode)
	}
	sm.s.LastErrorDetail = RedactText(detail)

	// 5 分钟内最多自动重启 5 次（1/2/4/8/16s）；第 6 次需要重启时进入 failed（AC-33a）
	if len(pruned) > MaxRestartsInWindow {
		sm.s.State = StateFailed
		sm.s.BackoffLevel = len(sm.cfg.BackoffSteps)
		sm.s.NextRetryUnix = 0
		sm.nextRetryAt = time.Time{}
		return StateFailed, 0, sm.saveLocked()
	}

	idx := len(pruned) - 1
	if idx >= len(sm.cfg.BackoffSteps) {
		idx = len(sm.cfg.BackoffSteps) - 1
	}
	delay := sm.cfg.BackoffSteps[idx]
	sm.s.BackoffLevel = idx + 1
	sm.s.State = StateBackoff
	sm.nextRetryAt = now.Add(delay)
	sm.s.NextRetryUnix = sm.nextRetryAt.Unix()
	return StateBackoff, delay, sm.saveLocked()
}

// TryTriggerBackoffStart checks if backoff expired AND desired==running AND not in maintenance.
func (sm *StateMachine) TryTriggerBackoffStart(activeGenID string) (shouldStart bool, gen int, err error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if sm.s.State != StateBackoff {
		return false, 0, nil
	}
	if sm.s.Desired != DesiredRunning {
		sm.s.State = StateStopped
		sm.s.NextRetryUnix = 0
		sm.nextRetryAt = time.Time{}
		return false, 0, sm.saveLocked()
	}
	if sm.clock.Now().Before(sm.nextRetryAt) {
		return false, 0, nil
	}
	sm.s.State = StateStarting
	sm.s.ActiveGenerationID = activeGenID
	sm.s.LaunchGeneration++
	sm.s.HealthFailCount = 0
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	if err := sm.saveLocked(); err != nil {
		return false, 0, err
	}
	return true, sm.s.LaunchGeneration, nil
}

// EnterMaintenance transitions into maintenance mode bound to a verified U2 job ID.
func (sm *StateMachine) EnterMaintenance(jobID string) error {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if jobID == "" {
		return errors.New("missing_job_id")
	}
	if sm.s.State == StateMaintenance {
		if sm.s.MaintenanceJobID == jobID {
			return nil // 幂等
		}
		return fmt.Errorf("maintenance_conflict: already locked by %s", sm.s.MaintenanceJobID)
	}
	if sm.s.State == StateRecoveryRequired {
		return errors.New("recovery_required")
	}
	sm.s.State = StateMaintenance
	sm.s.MaintenanceJobID = jobID
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	return sm.saveLocked()
}

// SwitchGeneration advances launch generation inside an authorized maintenance transaction (WIN5).
func (sm *StateMachine) SwitchGeneration(jobID, activeGenID string) (int, error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if sm.s.State != StateMaintenance {
		return 0, errors.New("not_in_maintenance")
	}
	if jobID == "" || sm.s.MaintenanceJobID != jobID {
		return 0, fmt.Errorf("maintenance_job_mismatch: expected %s", sm.s.MaintenanceJobID)
	}
	if activeGenID == "" {
		return 0, errors.New("missing_generation_id")
	}
	sm.s.ActiveGenerationID = activeGenID
	sm.s.LaunchGeneration++
	sm.s.HealthFailCount = 0
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	if err := sm.saveLocked(); err != nil {
		return 0, err
	}
	return sm.s.LaunchGeneration, nil
}

// ExitMaintenance leaves maintenance mode for the matching job ID and reconciles desired state.
func (sm *StateMachine) ExitMaintenance(jobID, activeGenID string, enterRecovery bool) (shouldStart bool, gen int, err error) {
	shouldStart, _, gen, err = sm.ExitMaintenanceWithChild(jobID, activeGenID, enterRecovery, false)
	return shouldStart, gen, err
}

// ExitMaintenanceWithChild reconciles desired state on maintenance exit when a verified child may already be running.
//   - enterRecovery=true -> StateRecoveryRequired (blocks auto-restart and reset);
//   - Desired=stopped (e.g. user ran stop during maintenance, AC-35b/c) -> StateStopped + shouldStopChild=childAlive;
//   - Desired=running && childAlive -> StateRunning directly (preserves verified PID);
//   - Desired=running && !childAlive -> StateStarting + shouldStart=true.
func (sm *StateMachine) ExitMaintenanceWithChild(jobID, activeGenID string, enterRecovery bool, childAliveOnGen bool) (shouldStart bool, shouldStopChild bool, gen int, err error) {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if sm.s.State != StateMaintenance {
		return false, false, 0, errors.New("not_in_maintenance")
	}
	if sm.s.MaintenanceJobID != jobID {
		return false, false, 0, fmt.Errorf("maintenance_job_mismatch: expected %s", sm.s.MaintenanceJobID)
	}
	sm.s.MaintenanceJobID = ""
	if activeGenID != "" {
		sm.s.ActiveGenerationID = activeGenID
	}
	if enterRecovery {
		sm.s.State = StateRecoveryRequired
		return false, childAliveOnGen, 0, sm.saveLocked()
	}
	if sm.s.Desired == DesiredRunning {
		if childAliveOnGen {
			sm.s.State = StateRunning
			sm.s.HealthFailCount = 0
			sm.healthySince = sm.clock.Now()
			sm.s.HealthySinceUnix = sm.healthySince.Unix()
			return false, false, sm.s.LaunchGeneration, sm.saveLocked()
		}
		sm.s.State = StateStarting
		sm.s.LaunchGeneration++
		sm.s.HealthFailCount = 0
		return true, false, sm.s.LaunchGeneration, sm.saveLocked()
	}
	sm.s.State = StateStopped
	return false, childAliveOnGen, 0, sm.saveLocked()
}

// Reset clears failure window from failed state only (cannot clear maintenance or recovery_required).
func (sm *StateMachine) Reset() error {
	sm.mu.Lock()
	defer sm.mu.Unlock()

	if sm.s.State == StateMaintenance {
		return errors.New("reset_forbidden_in_maintenance")
	}
	if sm.s.State == StateRecoveryRequired {
		return errors.New("reset_forbidden_in_recovery_required")
	}
	if sm.s.State != StateFailed && sm.s.State != StateStopped {
		return fmt.Errorf("reset_only_from_failed_or_stopped: current=%s", sm.s.State)
	}
	sm.s.State = StateStopped
	sm.s.Desired = DesiredStopped
	sm.s.SessionStopped = false
	sm.s.StoppedSessionID = ""
	sm.s.BackoffLevel = 0
	sm.s.FailureTimesUnix = nil
	sm.s.NextRetryUnix = 0
	sm.nextRetryAt = time.Time{}
	// 保留 LastErrorCode / LastErrorDetail 供最近诊断审计（phase-7.md）
	return sm.saveLocked()
}
