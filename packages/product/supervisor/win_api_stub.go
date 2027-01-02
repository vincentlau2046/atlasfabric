//go:build !windows

package main

import (
	"errors"
	"fmt"
	"os"
	"time"
)

func GetCurrentUserSID() (string, error) {
	return fmt.Sprintf("UID-%d", os.Getuid()), nil
}

func GetLogonSessionID() (string, error) {
	return "nonwin-session-0", nil
}

func RestrictPathACL(path, sid string) error {
	return nil
}

func AcquireNamedMutex(name, sid string) (uintptr, error) {
	return 1, nil
}

func ReleaseNamedMutex(h uintptr) {}

func CreateKillOnCloseJob() (uintptr, error) {
	return 1, nil
}

func CloseWinHandle(h uintptr) {}

func InspectProcess(pid int) ProcessInfo {
	if pid <= 0 {
		return ProcessInfo{State: "dead", Reason: "invalid_pid", PID: pid}
	}
	return ProcessInfo{State: "unknown", Reason: "non_windows_stub", PID: pid}
}

func TerminateVerified(pid int, expected ProcessInfo) error {
	return errors.New("non_windows_stub")
}

type ManagedChild struct {
	Handle       uintptr
	PID          int
	CreationTime string
	ExePath      string
	SID          string
}

func (c *ManagedChild) Wait() int { return 0 }
func (c *ManagedChild) WaitTimeout(d time.Duration) (bool, int) {
	return true, 0
}
func (c *ManagedChild) Close() {}

func SpawnChildInJob(job uintptr, exe string, args []string, env []string, logFilePath, sid string) (*ManagedChild, error) {
	return nil, errors.New("windows_only")
}

type WinPipeServer struct{}

func NewWinPipeServer(pipePath, sid string, engine *ProtocolEngine) (*WinPipeServer, error) {
	return nil, errors.New("windows_only")
}

func (s *WinPipeServer) Stop() {}

func PipeRoundTripRaw(pipeName string, timeout time.Duration, buildReq func(greeting []byte) ([]byte, uint32, error)) ([]byte, error) {
	return nil, errors.New("windows_only")
}
