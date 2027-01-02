package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type fakeClock struct {
	now time.Time
}

func (c *fakeClock) Now() time.Time        { return c.now }
func (c *fakeClock) Advance(d time.Duration) { c.now = c.now.Add(d) }

func TestBackoff1_2_4_8_16_AndSixthCrashEntersFailedAndSurvivesRestart(t *testing.T) {
	dir := t.TempDir()
	statePath := filepath.Join(dir, "state", "supervisor-state.json")
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	cfg := DefaultTimingConfig()

	sm, err := NewStateMachine(statePath, "", cfg, clk)
	if err != nil {
		t.Fatalf("NewStateMachine: %v", err)
	}
	if _, err := sm.RequestStart(9200, "0.1.83-aaa"); err != nil {
		t.Fatalf("RequestStart: %v", err)
	}

	wantDelays := []time.Duration{
		1 * time.Second,
		2 * time.Second,
		4 * time.Second,
		8 * time.Second,
		16 * time.Second,
	}
	for i, want := range wantDelays {
		st, delay, err := sm.OnChildExit(1, "crash", "boom")
		if err != nil {
			t.Fatalf("crash %d: %v", i+1, err)
		}
		if st != StateBackoff {
			t.Fatalf("crash %d: want backoff, got %s", i+1, st)
		}
		if delay != want {
			t.Fatalf("crash %d: want delay %s, got %s", i+1, want, delay)
		}
		// Before deadline: must not start
		clk.Advance(delay - 100*time.Millisecond)
		if ok, _, _ := sm.TryTriggerBackoffStart("0.1.83-aaa"); ok {
			t.Fatalf("crash %d: started prematurely", i+1)
		}
		// At deadline: must start
		clk.Advance(100 * time.Millisecond)
		ok, _, err := sm.TryTriggerBackoffStart("0.1.83-aaa")
		if err != nil || !ok {
			t.Fatalf("crash %d: expected backoff start, ok=%v err=%v", i+1, ok, err)
		}
	}

	// 6th crash within 5 min => failed!
	st, delay, err := sm.OnChildExit(1, "crash6", "boom6")
	if err != nil {
		t.Fatalf("crash 6: %v", err)
	}
	if st != StateFailed || delay != 0 {
		t.Fatalf("crash 6: want failed/0, got %s/%s", st, delay)
	}

	// Reopening supervisor must NOT clear failed window (AC-33a)
	sm2, err := NewStateMachine(statePath, "", cfg, clk)
	if err != nil {
		t.Fatalf("reload sm: %v", err)
	}
	if sm2.Snapshot().State != StateFailed {
		t.Fatalf("reloaded state = %s, want failed", sm2.Snapshot().State)
	}
	if _, err := sm2.RequestStart(9200, "0.1.83-aaa"); err == nil {
		t.Fatalf("start from failed must be refused before reset")
	}

	// Reset clears window while preserving last_error_code, then explicit start works
	if err := sm2.Reset(); err != nil {
		t.Fatalf("Reset: %v", err)
	}
	snap := sm2.Snapshot()
	if snap.State != StateStopped || snap.BackoffLevel != 0 || len(snap.FailureTimesUnix) != 0 {
		t.Fatalf("after reset unexpected snapshot: %+v", snap)
	}
	if snap.LastErrorCode == "" {
		t.Fatalf("reset must preserve last diagnostic error code")
	}
	if _, err := sm2.RequestStart(9200, "0.1.83-aaa"); err != nil {
		t.Fatalf("start after reset failed: %v", err)
	}
}

func TestDegradedDoesNotChangeGenerationAndStopDuringBackoffPreventsRestart(t *testing.T) {
	dir := t.TempDir()
	statePath := filepath.Join(dir, "state", "supervisor-state.json")
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	sm, _ := NewStateMachine(statePath, "", DefaultTimingConfig(), clk)

	gen1, _ := sm.RequestStart(9200, "0.1.83-aaa")
	_ = sm.OnChildHealthy(1001, "134433390000000001", "inst-1", "0.1.83", "0.1.83-aaa")

	// 2 failures stay running, 3rd enters degraded while preserving generation & PID (AC-33b)
	for i := 1; i <= 2; i++ {
		entered, _ := sm.OnHealthProbeFailure("timeout")
		if entered || sm.Snapshot().State != StateRunning {
			t.Fatalf("fail %d should remain running", i)
		}
	}
	entered, _ := sm.OnHealthProbeFailure("timeout")
	if !entered || sm.Snapshot().State != StateDegraded {
		t.Fatalf("3rd failure must enter degraded")
	}
	if sm.Snapshot().LaunchGeneration != gen1 || sm.Snapshot().ChildPID != 1001 {
		t.Fatalf("degraded changed generation/pid")
	}
	// Recovery restores running with same generation
	_ = sm.OnChildHealthy(1001, "134433390000000001", "inst-1", "0.1.83", "0.1.83-aaa")
	if sm.Snapshot().State != StateRunning || sm.Snapshot().LaunchGeneration != gen1 {
		t.Fatalf("recovery failed to preserve instance")
	}

	// Crash into backoff -> user stop -> advance clock -> 0 restarts (AC-33b)
	st, delay, _ := sm.OnChildExit(1, "crash", "x")
	if st != StateBackoff || delay != 1*time.Second {
		t.Fatalf("expected 1s backoff, got %s %s", st, delay)
	}
	if _, err := sm.RequestStop(true, "sess-1"); err != nil {
		t.Fatalf("RequestStop: %v", err)
	}
	clk.Advance(10 * time.Minute)
	if ok, _, _ := sm.TryTriggerBackoffStart("0.1.83-aaa"); ok {
		t.Fatalf("backoff must NOT restart after desired=stopped")
	}
	if sm.Snapshot().LaunchGeneration != gen1 {
		t.Fatalf("launch generation incremented after stop during backoff")
	}
}

func TestHealthyTenMinutesClearsBackoffAndNonRetryableExitFailsImmediately(t *testing.T) {
	dir := t.TempDir()
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	sm, _ := NewStateMachine(filepath.Join(dir, "s.json"), "", DefaultTimingConfig(), clk)

	_, _ = sm.RequestStart(9200, "0.1.83-aaa")
	_, _, _ = sm.OnChildExit(1, "crash", "")
	clk.Advance(2 * time.Second)
	_, _, _ = sm.TryTriggerBackoffStart("0.1.83-aaa")
	_ = sm.OnChildHealthy(2002, "134433390000000002", "inst-2", "0.1.83", "0.1.83-aaa")
	if sm.Snapshot().BackoffLevel == 0 {
		t.Fatalf("expected non-zero backoff level before 10m healthy")
	}
	clk.Advance(10*time.Minute + time.Second)
	_ = sm.OnChildHealthy(2002, "134433390000000002", "inst-2", "0.1.83", "0.1.83-aaa")
	if sm.Snapshot().BackoffLevel != 0 || len(sm.Snapshot().FailureTimesUnix) != 0 {
		t.Fatalf("10m continuous healthy must clear backoff level: %+v", sm.Snapshot())
	}

	// Non-retryable exit 3 (port conflict) immediately enters failed
	st, delay, _ := sm.OnChildExit(3, "port_conflict", "port 9200 in use")
	if st != StateFailed || delay != 0 {
		t.Fatalf("port conflict must enter failed immediately without backoff, got %s/%s", st, delay)
	}
}

func TestMaintenanceBlocksAutoRestartAndResetAndHonorsStop(t *testing.T) {
	dir := t.TempDir()
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	sm, _ := NewStateMachine(filepath.Join(dir, "m.json"), "", DefaultTimingConfig(), clk)
	_, _ = sm.RequestStart(9200, "0.1.83-aaa")
	_ = sm.OnChildHealthy(3003, "134433390000000003", "inst-3", "0.1.83", "0.1.83-aaa")

	if err := sm.EnterMaintenance("job-1234567890abcdef"); err != nil {
		t.Fatalf("EnterMaintenance: %v", err)
	}
	// Reset forbidden during maintenance
	if err := sm.Reset(); err == nil {
		t.Fatalf("reset must be forbidden in maintenance")
	}
	// Gateway killed during maintenance => 0 auto restarts (AC-33c)
	st, delay, _ := sm.OnChildExit(1, "killed", "")
	if st != StateMaintenance || delay != 0 {
		t.Fatalf("maintenance child exit must not schedule restart: %s/%s", st, delay)
	}
	// User stop during maintenance records desired=stopped without breaking maintenance
	inMaint, err := sm.RequestStop(true, "sess-1")
	if err != nil || !inMaint {
		t.Fatalf("RequestStop in maintenance: inMaint=%v err=%v", inMaint, err)
	}
	// Exiting maintenance must respect desired=stopped (shouldStart == false)
	shouldStart, _, err := sm.ExitMaintenance("job-1234567890abcdef", "0.1.83-bbb", false)
	if err != nil || shouldStart || sm.Snapshot().State != StateStopped {
		t.Fatalf("ExitMaintenance must honor desired=stopped: shouldStart=%v state=%s err=%v", shouldStart, sm.Snapshot().State, err)
	}
}

func TestProtocolEngineIdempotencySecurityAndFrameCap(t *testing.T) {
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	token := "synthetic-sup-token-0123456789abcdef"
	sid := "S-1-5-21-1001"
	inst := "sup-inst-1"
	calls := 0
	eng := NewProtocolEngine(token, sid, inst, func(req PipeRequest) (map[string]any, string, string) {
		calls++
		return map[string]any{"count": calls, "action": req.Action}, "", ""
	}, clk)

	if err := eng.CheckFrameLength(MaxPipeFrameBytes + 1); err == nil {
		t.Fatalf("frame > 64 KiB must be rejected before allocation")
	}

	makeReq := func(ch, reqID, action, expInst string, params map[string]any, tok string) []byte {
		mac := ComputeRequestMAC(tok, ch, reqID, action, expInst, CanonicalParamsDigest(params))
		b, _ := json.Marshal(PipeRequest{
			ProtocolVersion:  SupervisorProtocolVersion,
			Challenge:        ch,
			RequestID:        reqID,
			Action:           action,
			ExpectedInstance: expInst,
			Params:           params,
			MAC:              mac,
		})
		return b
	}

	// Cross-SID rejected
	g, ts := eng.IssueGreeting()
	rCross := eng.HandleRequest("S-1-5-21-9999", g.Challenge, ts, makeReq(g.Challenge, "r1", "start", inst, nil, token))
	if rCross.OK || rCross.Error != "caller_sid_mismatch" || calls != 0 {
		t.Fatalf("cross SID not rejected: %+v calls=%d", rCross, calls)
	}

	// Forbidden arbitrary program path rejected
	g2, ts2 := eng.IssueGreeting()
	rPath := eng.HandleRequest(sid, g2.Challenge, ts2, makeReq(g2.Challenge, "r2", "start", inst, map[string]any{"python_path": "C:\\evil.exe"}, token))
	if rPath.OK || rPath.Error != "forbidden_parameter" || calls != 0 {
		t.Fatalf("forbidden param not rejected: %+v", rPath)
	}

	// Duplicate request_id executes handler EXACTLY ONCE (AC-33c)
	g3, ts3 := eng.IssueGreeting()
	rFirst := eng.HandleRequest(sid, g3.Challenge, ts3, makeReq(g3.Challenge, "req-idem-1", "start", inst, map[string]any{"port": 9200}, token))
	if !rFirst.OK || calls != 1 {
		t.Fatalf("first start failed: %+v calls=%d", rFirst, calls)
	}
	g4, ts4 := eng.IssueGreeting()
	rDup := eng.HandleRequest(sid, g4.Challenge, ts4, makeReq(g4.Challenge, "req-idem-1", "start", inst, map[string]any{"port": 9200}, token))
	if !rDup.OK || !rDup.Replayed || calls != 1 {
		t.Fatalf("duplicate request_id re-executed handler: %+v calls=%d", rDup, calls)
	}

	// Same request_id with DIFFERENT intent rejected
	g5, ts5 := eng.IssueGreeting()
	rConflict := eng.HandleRequest(sid, g5.Challenge, ts5, makeReq(g5.Challenge, "req-idem-1", "stop", inst, nil, token))
	if rConflict.OK || rConflict.Error != "idempotency_conflict" || calls != 1 {
		t.Fatalf("idempotency conflict not rejected: %+v", rConflict)
	}

	// Replay old challenge g3 rejected
	g6, ts6 := eng.IssueGreeting()
	rRep := eng.HandleRequest(sid, g6.Challenge, ts6, makeReq(g3.Challenge, "req-new", "status", inst, nil, token))
	if rRep.OK || rRep.Error != "replay_detected" {
		t.Fatalf("replayed challenge not rejected: %+v", rRep)
	}
}

func TestRollingLoggerRedactsSecretsAndRotates(t *testing.T) {
	dir := t.TempDir()
	logPath := filepath.Join(dir, "supervisor.log")
	lg := NewRollingLogger(logPath, 220, 3, "")
	secretHex := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	for i := 0; i < 8; i++ {
		lg.Log("info", "test", "sk-secret1234567890", StateRunning, i, i, "Bearer tok123 "+secretHex+" http://alice:superpass@proxy.test:8080")
	}
	for _, p := range []string{logPath, logPath + ".1", logPath + ".2"} {
		b, err := os.ReadFile(p)
		if err != nil {
			t.Fatalf("expected rotated file %s: %v", p, err)
		}
		txt := string(b)
		for _, leaked := range []string{"sk-secret1234567890", "tok123", secretHex, "superpass"} {
			if strings.Contains(txt, leaked) {
				t.Fatalf("secret %q leaked into %s", leaked, p)
			}
		}
	}
	if _, err := os.Stat(logPath + ".3"); !os.IsNotExist(err) {
		t.Fatalf("maxFiles=3 exceeded: .3 file exists")
	}
}

func TestAutostartSessionStopVsNewLogonAndBlockingStatesAC34d(t *testing.T) {
	dir := t.TempDir()
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	sm, _ := NewStateMachine(filepath.Join(dir, "s.json"), "", DefaultTimingConfig(), clk)
	_, _ = sm.RequestStart(9200, "0.1.84-aaa")
	_ = sm.OnChildHealthy(100, "134433390000000001", "inst-1", "0.1.84", "0.1.84-aaa")

	// User stop in session A ("00000000-00010001")
	if _, err := sm.RequestStop(true, "00000000-00010001"); err != nil {
		t.Fatalf("RequestStop: %v", err)
	}
	_ = sm.MarkStopped()

	// ① Retry logon task in SAME session A => MUST stay stopped (AC-34d)
	allow, reason := sm.ShouldLogonStart("00000000-00010001")
	if allow || reason != "suppressed_by_same_session_stop" {
		t.Fatalf("same-session retry must be suppressed, got allow=%v reason=%s", allow, reason)
	}

	// ② New logon session B ("00000000-00020002") => MUST be allowed to start (AC-34d)
	allow2, reason2 := sm.ShouldLogonStart("00000000-00020002")
	if !allow2 || reason2 != "ok" {
		t.Fatalf("new logon session must be allowed, got allow=%v reason=%s", allow2, reason2)
	}

	// ③ Failed / maintenance / recovery_required MUST override autostart even on a brand-new logon session
	_, _, _ = sm.OnChildExit(3, "port_conflict", "in use")
	if sm.Snapshot().State != StateFailed {
		// Force failed from desired=running
		_, _ = sm.RequestStart(9200, "0.1.84-aaa")
		_, _, _ = sm.OnChildExit(3, "port_conflict", "in use")
	}
	allowF, reasonF := sm.ShouldLogonStart("00000000-00030003")
	if allowF || reasonF != "blocked_by_failed" {
		t.Fatalf("failed state must block logon autostart: allow=%v reason=%s", allowF, reasonF)
	}

	_ = sm.Reset()
	_ = sm.EnterMaintenance("job-abc")
	allowM, reasonM := sm.ShouldLogonStart("00000000-00040004")
	if allowM || reasonM != "blocked_by_maintenance" {
		t.Fatalf("maintenance must block logon autostart: allow=%v reason=%s", allowM, reasonM)
	}
}

func TestBuildLogonTaskXMLHasZeroCredentialsAndNoTimeLimit(t *testing.T) {
	xmlStr := BuildLogonTaskXML("S-1-5-21-1001", `C:\Users\vince\中文 路径\supervisor\af-supervisor.exe`, `C:\Users\vince\中文 路径`, 9200)
	for _, must := range []string{
		"<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>",
		"<RunLevel>LeastPrivilege</RunLevel>",
		"<LogonTrigger>",
		"<UserId>S-1-5-21-1001</UserId>",
		"logon-start --root",
	} {
		if !strings.Contains(xmlStr, must) {
			t.Fatalf("XML missing %q", must)
		}
	}
	for _, banned := range []string{"HTTP_PROXY", "HTTPS_PROXY", "sk-", "Bearer", "HighestAvailable"} {
		if strings.Contains(xmlStr, banned) {
			t.Fatalf("XML must not contain %q", banned)
		}
	}
}

func TestWIN5SwitchGenerationMaintenanceStopAndRecovery(t *testing.T) {
	dir := t.TempDir()
	clk := &fakeClock{now: time.Unix(1700000000, 0)}
	sm, _ := NewStateMachine(filepath.Join(dir, "s.json"), "", DefaultTimingConfig(), clk)
	caps := CurrentCapabilities()
	if !caps.GenerationSwitch || !caps.Maintenance || !caps.Shutdown {
		t.Fatalf("WIN5 capabilities must enable generation_switch/maintenance/shutdown: %+v", caps)
	}

	_, _ = sm.RequestStart(9200, "0.1.84-old")
	_ = sm.OnChildHealthy(100, "134433390000000001", "inst-old", "0.1.84", "0.1.84-old")
	if err := sm.EnterMaintenance("job-win5-1"); err != nil {
		t.Fatalf("EnterMaintenance: %v", err)
	}

	// SwitchGeneration inside maintenance advances generation without leaving maintenance
	if _, err := sm.SwitchGeneration("wrong-job", "0.1.85-new"); err == nil {
		t.Fatalf("SwitchGeneration with wrong job must fail")
	}
	gen2, err := sm.SwitchGeneration("job-win5-1", "0.1.85-new")
	if err != nil || gen2 <= 1 {
		t.Fatalf("SwitchGeneration failed: gen=%d err=%v", gen2, err)
	}
	_ = sm.OnChildHealthy(200, "134433390000000002", "inst-new", "0.1.85", "0.1.85-new")
	if sm.Snapshot().State != StateMaintenance || sm.Snapshot().RunningVersion != "0.1.85" {
		t.Fatalf("expected maintenance state with verified 0.1.85 child, got %+v", sm.Snapshot())
	}

	// Case 1: User stops during maintenance -> ExitMaintenanceWithChild honors desired=stopped and requests child stop (AC-35b/c)
	inMaint, err := sm.RequestStop(true, "sess-1")
	if err != nil || !inMaint {
		t.Fatalf("RequestStop in maintenance failed: inMaint=%v err=%v", inMaint, err)
	}
	shouldStart, shouldStop, _, err := sm.ExitMaintenanceWithChild("job-win5-1", "0.1.85-new", false, true)
	if err != nil || shouldStart || !shouldStop || sm.Snapshot().State != StateStopped {
		t.Fatalf("ExitMaintenanceWithChild must honor desired=stopped: start=%v stop=%v state=%s err=%v", shouldStart, shouldStop, sm.Snapshot().State, err)
	}

	// Case 2: Happy path with child already healthy on target gen -> transitions straight to running (no duplicate restart)
	_, _ = sm.RequestStart(9200, "0.1.84-old")
	_ = sm.EnterMaintenance("job-win5-2")
	_, _ = sm.SwitchGeneration("job-win5-2", "0.1.85-new")
	_ = sm.OnChildHealthy(300, "134433390000000003", "inst-new2", "0.1.85", "0.1.85-new")
	shouldStart2, shouldStop2, _, err := sm.ExitMaintenanceWithChild("job-win5-2", "0.1.85-new", false, true)
	if err != nil || shouldStart2 || shouldStop2 || sm.Snapshot().State != StateRunning {
		t.Fatalf("ExitMaintenanceWithChild happy path failed: start=%v stop=%v state=%s err=%v", shouldStart2, shouldStop2, sm.Snapshot().State, err)
	}

	// Case 3: Double failure -> recovery_required blocks reset and logon autostart, and survives child exit + MarkStopped
	_ = sm.EnterMaintenance("job-win5-3")
	_, shouldStopRec, _, err := sm.ExitMaintenanceWithChild("job-win5-3", "0.1.84-old", true, true)
	if err != nil || !shouldStopRec || sm.Snapshot().State != StateRecoveryRequired {
		t.Fatalf("expected recovery_required+stopChild: state=%s stop=%v err=%v", sm.Snapshot().State, shouldStopRec, err)
	}
	if stAfterExit, delay, _ := sm.OnChildExit(0, "exit_0", "drained_for_recovery"); stAfterExit != StateRecoveryRequired || delay != 0 {
		t.Fatalf("OnChildExit must preserve recovery_required with zero retry: state=%s delay=%v", stAfterExit, delay)
	}
	_ = sm.MarkStopped()
	if sm.Snapshot().State != StateRecoveryRequired {
		t.Fatalf("MarkStopped must preserve recovery_required: state=%s", sm.Snapshot().State)
	}
	if err := sm.Reset(); err == nil {
		t.Fatalf("reset must be forbidden in recovery_required")
	}
	if allow, reason := sm.ShouldLogonStart("new-session"); allow || reason != "blocked_by_recovery_required" {
		t.Fatalf("autostart must be blocked in recovery_required: allow=%v reason=%s", allow, reason)
	}
}
