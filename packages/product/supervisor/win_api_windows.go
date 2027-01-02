//go:build windows

package main

import (
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

var (
	modKernel32 = syscall.NewLazyDLL("kernel32.dll")
	modAdvapi32 = syscall.NewLazyDLL("advapi32.dll")

	procGetCurrentProcess     = modKernel32.NewProc("GetCurrentProcess")
	procGetCurrentThread      = modKernel32.NewProc("GetCurrentThread")
	procOpenProcess           = modKernel32.NewProc("OpenProcess")
	procGetExitCodeProcess    = modKernel32.NewProc("GetExitCodeProcess")
	procGetProcessTimes       = modKernel32.NewProc("GetProcessTimes")
	procQueryFullProcImgNameW = modKernel32.NewProc("QueryFullProcessImageNameW")
	procTerminateProcess      = modKernel32.NewProc("TerminateProcess")
	procWaitForSingleObject   = modKernel32.NewProc("WaitForSingleObject")
	procWaitForMultipleObjs   = modKernel32.NewProc("WaitForMultipleObjects")
	procCreateMutexW          = modKernel32.NewProc("CreateMutexW")
	procReleaseMutex          = modKernel32.NewProc("ReleaseMutex")
	procCreateEventW          = modKernel32.NewProc("CreateEventW")
	procSetEvent              = modKernel32.NewProc("SetEvent")
	procResetEvent            = modKernel32.NewProc("ResetEvent")
	procCreateJobObjectW      = modKernel32.NewProc("CreateJobObjectW")
	procSetInfoJobObject      = modKernel32.NewProc("SetInformationJobObject")
	procAssignProcToJob       = modKernel32.NewProc("AssignProcessToJobObject")
	procResumeThread          = modKernel32.NewProc("ResumeThread")
	procSetHandleInformation  = modKernel32.NewProc("SetHandleInformation")
	procCreateNamedPipeW      = modKernel32.NewProc("CreateNamedPipeW")
	procConnectNamedPipe      = modKernel32.NewProc("ConnectNamedPipe")
	procDisconnectNamedPipe   = modKernel32.NewProc("DisconnectNamedPipe")
	procFlushFileBuffers      = modKernel32.NewProc("FlushFileBuffers")
	procCreateFileW           = modKernel32.NewProc("CreateFileW")
	procWaitNamedPipeW        = modKernel32.NewProc("WaitNamedPipeW")
	procReadFile              = modKernel32.NewProc("ReadFile")
	procWriteFile             = modKernel32.NewProc("WriteFile")
	procGetOverlappedResult   = modKernel32.NewProc("GetOverlappedResult")
	procCancelIoEx            = modKernel32.NewProc("CancelIoEx")
	procLocalFree             = modKernel32.NewProc("LocalFree")
	procCloseHandle           = modKernel32.NewProc("CloseHandle")

	procOpenProcessToken   = modAdvapi32.NewProc("OpenProcessToken")
	procOpenThreadToken    = modAdvapi32.NewProc("OpenThreadToken")
	procGetTokenInfo       = modAdvapi32.NewProc("GetTokenInformation")
	procConvertSidToStrW   = modAdvapi32.NewProc("ConvertSidToStringSidW")
	procConvertStrSDToSDW  = modAdvapi32.NewProc("ConvertStringSecurityDescriptorToSecurityDescriptorW")
	procGetSDDacl          = modAdvapi32.NewProc("GetSecurityDescriptorDacl")
	procSetNamedSecInfoW   = modAdvapi32.NewProc("SetNamedSecurityInfoW")
	procImpersonatePipeCli = modAdvapi32.NewProc("ImpersonateNamedPipeClient")
	procRevertToSelf       = modAdvapi32.NewProc("RevertToSelf")
)

const (
	winInvalidHandle = ^uintptr(0)

	winProcQueryLimited = 0x1000
	winProcTerminate    = 0x0001
	winSynchronize      = 0x00100000
	winStillActive      = 259

	winTokenQuery      = 0x0008
	winTokenUser       = 1
	winTokenStatistics = 10
	winSDDLRev1        = 1

	winSeFileObject        = 1
	winDaclSecInfo         = 0x00000004
	winProtectedDaclSecInf = 0x80000000

	winErrAccessDenied = 5
	winErrInvalidParam = 87
	winErrBrokenPipe   = 109
	winErrPipeBusy     = 231
	winErrNoData       = 232
	winErrPipeConn     = 535
	winErrIOPending    = 997

	winWaitObject0   = 0x00000000
	winWaitAbandoned = 0x00000080
	winWaitTimeout   = 0x00000102
	winWaitInfinite  = 0xFFFFFFFF

	winCreateSuspended   = 0x00000004
	winCreateNoWindow    = 0x08000000
	winCreateUnicodeEnv  = 0x00000400
	winHandleFlagInherit = 0x00000001
	winStartfUseStdHnd   = 0x00000100

	winJobObjExtLimitInfo      = 9
	winJobObjLimitKillOnClose  = 0x00002000

	winPipeAccessDuplex     = 0x00000003
	winFileFlagOverlapped   = 0x40000000
	winFileFlagFirstInst    = 0x00080000
	winPipeTypeByte         = 0x00000000
	winPipeReadmodeByte     = 0x00000000
	winPipeWait             = 0x00000000
	winPipeRejectRemote     = 0x00000008
	winGenericRead          = 0x80000000
	winGenericWrite         = 0x40000000
	winOpenExisting         = 3
	winSecSQOSPresent       = 0x00100000
	winSecImpersonation     = 0x00020000
)

type winSecurityAttributes struct {
	Length             uint32
	SecurityDescriptor uintptr
	InheritHandle      uint32
}

type winOverlapped struct {
	Internal     uintptr
	InternalHigh uintptr
	Offset       uint32
	OffsetHigh   uint32
	HEvent       uintptr
}

type winFiletime struct {
	Low  uint32
	High uint32
}

type winSIDAndAttributes struct {
	Sid        uintptr
	Attributes uint32
}

type winTokenUserStruct struct {
	User winSIDAndAttributes
}

type winJobBasicLimit struct {
	PerProcessUserTimeLimit int64
	PerJobUserTimeLimit     int64
	LimitFlags              uint32
	MinimumWorkingSetSize   uintptr
	MaximumWorkingSetSize   uintptr
	ActiveProcessLimit      uint32
	Affinity                uintptr
	PriorityClass           uint32
	SchedulingClass         uint32
}

type winIOCounters struct {
	ReadOperationCount  uint64
	WriteOperationCount uint64
	OtherOperationCount uint64
	ReadTransferCount   uint64
	WriteTransferCount  uint64
	OtherTransferCount  uint64
}

type winJobExtendedLimit struct {
	BasicLimitInformation winJobBasicLimit
	IoInfo                winIOCounters
	ProcessMemoryLimit    uintptr
	JobMemoryLimit        uintptr
	PeakProcessMemoryUsed uintptr
	PeakJobMemoryUsed     uintptr
}

func sidPtrToString(sidPtr uintptr) (string, error) {
	var strPtr *uint16
	r1, _, err := procConvertSidToStrW.Call(sidPtr, uintptr(unsafe.Pointer(&strPtr)))
	if r1 == 0 {
		return "", fmt.Errorf("ConvertSidToStringSidW failed: %w", err)
	}
	defer procLocalFree.Call(uintptr(unsafe.Pointer(strPtr)))
	return syscall.UTF16ToString((*[256]uint16)(unsafe.Pointer(strPtr))[:]), nil
}

func tokenUserSID(hTok uintptr) (string, error) {
	var needed uint32
	procGetTokenInfo.Call(hTok, winTokenUser, 0, 0, uintptr(unsafe.Pointer(&needed)))
	if needed == 0 {
		return "", errors.New("GetTokenInformation size failed")
	}
	buf := make([]byte, needed)
	r1, _, err := procGetTokenInfo.Call(hTok, winTokenUser, uintptr(unsafe.Pointer(&buf[0])), uintptr(needed), uintptr(unsafe.Pointer(&needed)))
	if r1 == 0 {
		return "", fmt.Errorf("GetTokenInformation failed: %w", err)
	}
	tu := (*winTokenUserStruct)(unsafe.Pointer(&buf[0]))
	return sidPtrToString(tu.User.Sid)
}

func sddlToSD(sddl string) (uintptr, error) {
	p, err := syscall.UTF16PtrFromString(sddl)
	if err != nil {
		return 0, err
	}
	var sd uintptr
	var sz uint32
	r1, _, e := procConvertStrSDToSDW.Call(
		uintptr(unsafe.Pointer(p)),
		winSDDLRev1,
		uintptr(unsafe.Pointer(&sd)),
		uintptr(unsafe.Pointer(&sz)),
	)
	if r1 == 0 {
		return 0, fmt.Errorf("ConvertStringSecurityDescriptorToSecurityDescriptorW failed: %w", e)
	}
	return sd, nil
}

type winLUID struct {
	LowPart  uint32
	HighPart int32
}

type winTokenStatisticsStruct struct {
	TokenId            winLUID
	AuthenticationId   winLUID
	ExpirationTime     int64
	TokenType          uint32
	ImpersonationLevel uint32
	DynamicCharged     uint32
	DynamicAvailable   uint32
	GroupCount         uint32
	PrivilegeCount     uint32
	ModifiedId         winLUID
}

func GetLogonSessionID() (string, error) {
	hProc, _, _ := procGetCurrentProcess.Call()
	var hTok uintptr
	r1, _, err := procOpenProcessToken.Call(hProc, winTokenQuery, uintptr(unsafe.Pointer(&hTok)))
	if r1 == 0 {
		return "", fmt.Errorf("OpenProcessToken failed: %w", err)
	}
	defer procCloseHandle.Call(hTok)
	var stats winTokenStatisticsStruct
	var needed uint32
	r2, _, e2 := procGetTokenInfo.Call(
		hTok,
		winTokenStatistics,
		uintptr(unsafe.Pointer(&stats)),
		unsafe.Sizeof(stats),
		uintptr(unsafe.Pointer(&needed)),
	)
	if r2 == 0 {
		return "", fmt.Errorf("GetTokenInformation(TokenStatistics) failed: %w", e2)
	}
	return fmt.Sprintf("%08x-%08x", uint32(stats.AuthenticationId.HighPart), stats.AuthenticationId.LowPart), nil
}

func GetCurrentUserSID() (string, error) {
	hProc, _, _ := procGetCurrentProcess.Call()
	var hTok uintptr
	r1, _, err := procOpenProcessToken.Call(hProc, winTokenQuery, uintptr(unsafe.Pointer(&hTok)))
	if r1 == 0 {
		return "", fmt.Errorf("OpenProcessToken failed: %w", err)
	}
	defer procCloseHandle.Call(hTok)
	return tokenUserSID(hTok)
}

func RestrictPathACL(path, sid string) error {
	st, err := os.Stat(path)
	if err != nil {
		return err
	}
	flags := ""
	if st.IsDir() {
		flags = "OICI"
	}
	sddl := fmt.Sprintf("D:P(A;%s;FA;;;%s)(A;%s;FA;;;SY)", flags, sid, flags)
	sd, err := sddlToSD(sddl)
	if err != nil {
		return err
	}
	defer procLocalFree.Call(sd)

	var daclPresent, daclDefaulted uint32
	var pDacl uintptr
	r1, _, e := procGetSDDacl.Call(
		sd,
		uintptr(unsafe.Pointer(&daclPresent)),
		uintptr(unsafe.Pointer(&pDacl)),
		uintptr(unsafe.Pointer(&daclDefaulted)),
	)
	if r1 == 0 || daclPresent == 0 {
		return fmt.Errorf("GetSecurityDescriptorDacl failed: %w", e)
	}
	pPath, err := syscall.UTF16PtrFromString(path)
	if err != nil {
		return err
	}
	rc, _, _ := procSetNamedSecInfoW.Call(
		uintptr(unsafe.Pointer(pPath)),
		winSeFileObject,
		winDaclSecInfo|winProtectedDaclSecInf,
		0, 0, pDacl, 0,
	)
	if rc != 0 {
		return fmt.Errorf("SetNamedSecurityInfoW rc=%d", rc)
	}
	return nil
}

func AcquireNamedMutex(name, sid string) (uintptr, error) {
	sd, err := sddlToSD(fmt.Sprintf("D:P(A;;GA;;;%s)", sid))
	if err != nil {
		return 0, err
	}
	defer procLocalFree.Call(sd)

	sa := winSecurityAttributes{
		Length:             uint32(unsafe.Sizeof(winSecurityAttributes{})),
		SecurityDescriptor: sd,
		InheritHandle:      0,
	}
	pName, err := syscall.UTF16PtrFromString(name)
	if err != nil {
		return 0, err
	}
	h, _, e := procCreateMutexW.Call(uintptr(unsafe.Pointer(&sa)), 0, uintptr(unsafe.Pointer(pName)))
	if h == 0 {
		return 0, fmt.Errorf("CreateMutexW failed: %w", e)
	}
	w, _, _ := procWaitForSingleObject.Call(h, 0)
	if w == winWaitObject0 || w == winWaitAbandoned {
		return h, nil
	}
	procCloseHandle.Call(h)
	if w == winWaitTimeout {
		return 0, errors.New("mutex_busy")
	}
	return 0, fmt.Errorf("WaitForSingleObject(mutex) code=%d", w)
}

func ReleaseNamedMutex(h uintptr) {
	if h == 0 || h == winInvalidHandle {
		return
	}
	procReleaseMutex.Call(h)
	procCloseHandle.Call(h)
}

func CreateKillOnCloseJob() (uintptr, error) {
	hJob, _, err := procCreateJobObjectW.Call(0, 0)
	if hJob == 0 {
		return 0, fmt.Errorf("CreateJobObjectW failed: %w", err)
	}
	var info winJobExtendedLimit
	info.BasicLimitInformation.LimitFlags = winJobObjLimitKillOnClose
	r1, _, e := procSetInfoJobObject.Call(
		hJob,
		winJobObjExtLimitInfo,
		uintptr(unsafe.Pointer(&info)),
		unsafe.Sizeof(info),
	)
	if r1 == 0 {
		procCloseHandle.Call(hJob)
		return 0, fmt.Errorf("SetInformationJobObject failed: %w", e)
	}
	return hJob, nil
}

func CloseWinHandle(h uintptr) {
	if h != 0 && h != winInvalidHandle {
		procCloseHandle.Call(h)
	}
}

func inspectOpenHandle(hProc uintptr, pid int) ProcessInfo {
	var code uint32
	r1, _, e := procGetExitCodeProcess.Call(hProc, uintptr(unsafe.Pointer(&code)))
	if r1 == 0 {
		return ProcessInfo{State: "unknown", Reason: fmt.Sprintf("exit_code_err:%v", e), PID: pid}
	}
	if code != winStillActive {
		return ProcessInfo{State: "dead", Reason: "exited", ExitCode: int(code), PID: pid}
	}
	var ftCreate, ftExit, ftKernel, ftUser winFiletime
	r2, _, e2 := procGetProcessTimes.Call(
		hProc,
		uintptr(unsafe.Pointer(&ftCreate)),
		uintptr(unsafe.Pointer(&ftExit)),
		uintptr(unsafe.Pointer(&ftKernel)),
		uintptr(unsafe.Pointer(&ftUser)),
	)
	if r2 == 0 {
		return ProcessInfo{State: "unknown", Reason: fmt.Sprintf("times_err:%v", e2), PID: pid}
	}
	ct := (uint64(ftCreate.High) << 32) | uint64(ftCreate.Low)

	buf := make([]uint16, 4096)
	sz := uint32(len(buf))
	exe := ""
	r3, _, _ := procQueryFullProcImgNameW.Call(hProc, 0, uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&sz)))
	if r3 != 0 && sz > 0 {
		exe = NormalizeExePath(syscall.UTF16ToString(buf[:sz]))
	}
	var procSID string
	var hTok uintptr
	if rt, _, _ := procOpenProcessToken.Call(hProc, winTokenQuery, uintptr(unsafe.Pointer(&hTok))); rt != 0 {
		if s, err := tokenUserSID(hTok); err == nil {
			procSID = s
		}
		procCloseHandle.Call(hTok)
	}
	return ProcessInfo{
		State:        "alive",
		PID:          pid,
		CreationTime: fmt.Sprintf("%d", ct),
		SID:          procSID,
		ExePath:      exe,
	}
}

func InspectProcess(pid int) ProcessInfo {
	if pid <= 0 {
		return ProcessInfo{State: "dead", Reason: "invalid_pid", PID: pid}
	}
	hProc, _, e := procOpenProcess.Call(winProcQueryLimited, 0, uintptr(pid))
	if hProc == 0 {
		if errno, ok := e.(syscall.Errno); ok {
			if errno == winErrAccessDenied {
				return ProcessInfo{State: "unknown", Reason: "access_denied", PID: pid}
			}
			if errno == winErrInvalidParam {
				return ProcessInfo{State: "dead", Reason: "not_found", PID: pid}
			}
		}
		return ProcessInfo{State: "unknown", Reason: fmt.Sprintf("open_err:%v", e), PID: pid}
	}
	defer procCloseHandle.Call(hProc)
	return inspectOpenHandle(hProc, pid)
}

func TerminateVerified(pid int, expected ProcessInfo) error {
	if pid <= 0 {
		return errors.New("invalid_pid")
	}
	hProc, _, e := procOpenProcess.Call(winProcQueryLimited|winProcTerminate|winSynchronize, 0, uintptr(pid))
	if hProc == 0 {
		if errno, ok := e.(syscall.Errno); ok && errno == winErrInvalidParam {
			return nil // already gone
		}
		return fmt.Errorf("open_for_terminate_failed: %w", e)
	}
	defer procCloseHandle.Call(hProc)
	obs := inspectOpenHandle(hProc, pid)
	if obs.State == "dead" {
		return nil
	}
	if ok, reason := IdentityMatches(obs, expected); !ok {
		return fmt.Errorf("identity_mismatch:%s", reason)
	}
	if r1, _, e2 := procTerminateProcess.Call(hProc, 1); r1 == 0 {
		if inspectOpenHandle(hProc, pid).State == "dead" {
			return nil
		}
		return fmt.Errorf("TerminateProcess failed: %w", e2)
	}
	procWaitForSingleObject.Call(hProc, 5000)
	return nil
}

type ManagedChild struct {
	Handle       uintptr
	PID          int
	CreationTime string
	ExePath      string
	SID          string
}

func (c *ManagedChild) Wait() int {
	if c == nil || c.Handle == 0 {
		return -1
	}
	procWaitForSingleObject.Call(c.Handle, 0xFFFFFFFF)
	var code uint32
	procGetExitCodeProcess.Call(c.Handle, uintptr(unsafe.Pointer(&code)))
	return int(code)
}

func (c *ManagedChild) WaitTimeout(d time.Duration) (exited bool, code int) {
	if c == nil || c.Handle == 0 {
		return true, 0
	}
	ms := uint32(d.Milliseconds())
	w, _, _ := procWaitForSingleObject.Call(c.Handle, uintptr(ms))
	if w == winWaitObject0 {
		var ec uint32
		procGetExitCodeProcess.Call(c.Handle, uintptr(unsafe.Pointer(&ec)))
		return true, int(ec)
	}
	return false, 0
}

func (c *ManagedChild) Close() {
	if c != nil && c.Handle != 0 {
		procCloseHandle.Call(c.Handle)
		c.Handle = 0
	}
}

func quoteWinArg(s string) string {
	return syscall.EscapeArg(s)
}

func buildWinEnvBlock(env []string) []uint16 {
	var out []uint16
	for _, kv := range env {
		u := syscall.StringToUTF16(kv) // includes trailing NUL
		out = append(out, u...)
	}
	out = append(out, 0) // double NUL terminator
	return out
}

// SpawnChildInJob spawns exe suspended with zero shell, assigns to job BEFORE resuming,
// and terminates immediately if job assignment fails so no orphan child is ever left behind.
func SpawnChildInJob(job uintptr, exe string, args []string, env []string, logFilePath, sid string) (*ManagedChild, error) {
	cmdParts := make([]string, 0, len(args)+1)
	cmdParts = append(cmdParts, quoteWinArg(exe))
	for _, a := range args {
		cmdParts = append(cmdParts, quoteWinArg(a))
	}
	cmdLine, err := syscall.UTF16PtrFromString(strings.Join(cmdParts, " "))
	if err != nil {
		return nil, err
	}
	appName, err := syscall.UTF16PtrFromString(exe)
	if err != nil {
		return nil, err
	}

	var logFile *os.File
	var si syscall.StartupInfo
	si.Cb = uint32(unsafe.Sizeof(si))
	inherit := false
	if logFilePath != "" {
		f, err := os.OpenFile(logFilePath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
		if err == nil {
			logFile = f
			if sid != "" {
				_ = RestrictPathACL(logFilePath, sid)
			}
			hLog := f.Fd()
			procSetHandleInformation.Call(hLog, winHandleFlagInherit, winHandleFlagInherit)
			si.Flags = winStartfUseStdHnd
			si.StdOutput = syscall.Handle(hLog)
			si.StdErr = syscall.Handle(hLog)
			inherit = true
		}
	}
	if logFile != nil {
		defer logFile.Close()
	}

	var envPtr *uint16
	var envBlock []uint16
	if len(env) > 0 {
		envBlock = buildWinEnvBlock(env)
		envPtr = &envBlock[0]
	}

	var pi syscall.ProcessInformation
	flags := uint32(winCreateSuspended | winCreateNoWindow | winCreateUnicodeEnv)
	err = syscall.CreateProcess(appName, cmdLine, nil, nil, inherit, flags, envPtr, nil, &si, &pi)
	if err != nil {
		return nil, fmt.Errorf("create_process_failed: %w", err)
	}

	// Assign to Job Object BEFORE ResumeThread; if assignment fails, kill immediately!
	if job != 0 {
		r1, _, eJob := procAssignProcToJob.Call(job, uintptr(pi.Process))
		if r1 == 0 {
			procTerminateProcess.Call(uintptr(pi.Process), 1)
			procCloseHandle.Call(uintptr(pi.Thread))
			procCloseHandle.Call(uintptr(pi.Process))
			return nil, fmt.Errorf("job_assign_failed: %w", eJob)
		}
	}

	info := inspectOpenHandle(uintptr(pi.Process), int(pi.ProcessId))
	if rRes, _, eRes := procResumeThread.Call(uintptr(pi.Thread)); rRes == ^uintptr(0) {
		procTerminateProcess.Call(uintptr(pi.Process), 1)
		procCloseHandle.Call(uintptr(pi.Thread))
		procCloseHandle.Call(uintptr(pi.Process))
		return nil, fmt.Errorf("resume_thread_failed: %w", eRes)
	}
	procCloseHandle.Call(uintptr(pi.Thread))

	return &ManagedChild{
		Handle:       uintptr(pi.Process),
		PID:          int(pi.ProcessId),
		CreationTime: info.CreationTime,
		ExePath:      info.ExePath,
		SID:          info.SID,
	}, nil
}

// ---------- Overlapped Named Pipe I/O helpers ----------

func overlappedReadExact(hPipe uintptr, count int, timeout time.Duration, stopEv uintptr) ([]byte, error) {
	out := make([]byte, count)
	got := 0
	deadline := time.Now().Add(timeout)
	ev, _, err := procCreateEventW.Call(0, 1, 0, 0)
	if ev == 0 {
		return nil, fmt.Errorf("CreateEventW failed: %w", err)
	}
	defer procCloseHandle.Call(ev)

	for got < count {
		rem := time.Until(deadline)
		if rem <= 0 {
			return nil, errors.New("pipe_timeout")
		}
		var ov winOverlapped
		ov.HEvent = ev
		procResetEvent.Call(ev)
		var n uint32
		r1, _, e := procReadFile.Call(
			hPipe,
			uintptr(unsafe.Pointer(&out[got])),
			uintptr(uint32(count-got)),
			uintptr(unsafe.Pointer(&n)),
			uintptr(unsafe.Pointer(&ov)),
		)
		if r1 == 0 {
			errno, _ := e.(syscall.Errno)
			if errno == winErrIOPending {
				ms := uint32(rem.Milliseconds())
				if ms == 0 {
					ms = 1
				}
				var w uintptr
				if stopEv != 0 {
					handles := [2]uintptr{ev, stopEv}
					w, _, _ = procWaitForMultipleObjs.Call(2, uintptr(unsafe.Pointer(&handles[0])), 0, uintptr(ms))
				} else {
					w, _, _ = procWaitForSingleObject.Call(ev, uintptr(ms))
				}
				if w == winWaitObject0 {
					r2, _, e2 := procGetOverlappedResult.Call(hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&n)), 0)
					if r2 == 0 {
						return nil, fmt.Errorf("pipe_read_err: %w", e2)
					}
				} else {
					procCancelIoEx.Call(hPipe, uintptr(unsafe.Pointer(&ov)))
					var cancelled uint32
					procGetOverlappedResult.Call(hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&cancelled)), 1)
					if stopEv != 0 && w == winWaitObject0+1 {
						return nil, errors.New("server_stopping")
					}
					return nil, errors.New("pipe_timeout")
				}
			} else if errno == winErrBrokenPipe || errno == winErrNoData {
				return nil, io.EOF
			} else {
				return nil, fmt.Errorf("pipe_read_err: %w", e)
			}
		}
		if n == 0 {
			return nil, io.EOF
		}
		got += int(n)
	}
	return out, nil
}

func overlappedWriteAll(hPipe uintptr, data []byte, timeout time.Duration, stopEv uintptr) error {
	sent := 0
	deadline := time.Now().Add(timeout)
	ev, _, err := procCreateEventW.Call(0, 1, 0, 0)
	if ev == 0 {
		return fmt.Errorf("CreateEventW failed: %w", err)
	}
	defer procCloseHandle.Call(ev)

	for sent < len(data) {
		rem := time.Until(deadline)
		if rem <= 0 {
			return errors.New("pipe_timeout")
		}
		var ov winOverlapped
		ov.HEvent = ev
		procResetEvent.Call(ev)
		var n uint32
		r1, _, e := procWriteFile.Call(
			hPipe,
			uintptr(unsafe.Pointer(&data[sent])),
			uintptr(uint32(len(data)-sent)),
			uintptr(unsafe.Pointer(&n)),
			uintptr(unsafe.Pointer(&ov)),
		)
		if r1 == 0 {
			errno, _ := e.(syscall.Errno)
			if errno == winErrIOPending {
				ms := uint32(rem.Milliseconds())
				if ms == 0 {
					ms = 1
				}
				var w uintptr
				if stopEv != 0 {
					handles := [2]uintptr{ev, stopEv}
					w, _, _ = procWaitForMultipleObjs.Call(2, uintptr(unsafe.Pointer(&handles[0])), 0, uintptr(ms))
				} else {
					w, _, _ = procWaitForSingleObject.Call(ev, uintptr(ms))
				}
				if w == winWaitObject0 {
					r2, _, e2 := procGetOverlappedResult.Call(hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&n)), 0)
					if r2 == 0 {
						return fmt.Errorf("pipe_write_err: %w", e2)
					}
				} else {
					procCancelIoEx.Call(hPipe, uintptr(unsafe.Pointer(&ov)))
					var cancelled uint32
					procGetOverlappedResult.Call(hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&cancelled)), 1)
					return errors.New("pipe_timeout")
				}
			} else {
				return fmt.Errorf("pipe_write_err: %w", e)
			}
		}
		sent += int(n)
	}
	return nil
}

func writeFramed(hPipe uintptr, payload []byte, timeout time.Duration, stopEv uintptr) error {
	hdr := make([]byte, 4+len(payload))
	binary.BigEndian.PutUint32(hdr[:4], uint32(len(payload)))
	copy(hdr[4:], payload)
	return overlappedWriteAll(hPipe, hdr, timeout, stopEv)
}

func getPipeClientSID(hPipe uintptr) (string, error) {
	r1, _, err := procImpersonatePipeCli.Call(hPipe)
	if r1 == 0 {
		return "", fmt.Errorf("ImpersonateNamedPipeClient failed: %w", err)
	}
	defer procRevertToSelf.Call()

	hThread, _, _ := procGetCurrentThread.Call()
	var hTok uintptr
	r2, _, e2 := procOpenThreadToken.Call(hThread, winTokenQuery, 1, uintptr(unsafe.Pointer(&hTok)))
	if r2 == 0 {
		return "", fmt.Errorf("OpenThreadToken failed: %w", e2)
	}
	defer procCloseHandle.Call(hTok)
	return tokenUserSID(hTok)
}

// WinPipeServer serves the protected local supervisor Named Pipe.
type WinPipeServer struct {
	pipePath string
	sid      string
	engine   *ProtocolEngine
	hPipe    uintptr
	stopEv   uintptr
	doneCh   chan struct{}
}

func NewWinPipeServer(pipePath, sid string, engine *ProtocolEngine) (*WinPipeServer, error) {
	sd, err := sddlToSD(fmt.Sprintf("D:P(A;;GA;;;%s)", sid))
	if err != nil {
		return nil, err
	}
	defer procLocalFree.Call(sd)

	sa := winSecurityAttributes{
		Length:             uint32(unsafe.Sizeof(winSecurityAttributes{})),
		SecurityDescriptor: sd,
		InheritHandle:      0,
	}
	pName, err := syscall.UTF16PtrFromString(pipePath)
	if err != nil {
		return nil, err
	}
	hPipe, _, e := procCreateNamedPipeW.Call(
		uintptr(unsafe.Pointer(pName)),
		winPipeAccessDuplex|winFileFlagOverlapped|winFileFlagFirstInst,
		winPipeTypeByte|winPipeReadmodeByte|winPipeWait|winPipeRejectRemote,
		1,
		MaxPipeFrameBytes,
		MaxPipeFrameBytes,
		5000,
		uintptr(unsafe.Pointer(&sa)),
	)
	if hPipe == winInvalidHandle || hPipe == 0 {
		return nil, fmt.Errorf("CreateNamedPipeW(%s) failed: %w", pipePath, e)
	}
	stopEv, _, e2 := procCreateEventW.Call(0, 1, 0, 0)
	if stopEv == 0 {
		procCloseHandle.Call(hPipe)
		return nil, fmt.Errorf("CreateEventW failed: %w", e2)
	}
	s := &WinPipeServer{
		pipePath: pipePath,
		sid:      sid,
		engine:   engine,
		hPipe:    hPipe,
		stopEv:   stopEv,
		doneCh:   make(chan struct{}),
	}
	go s.serveLoop()
	return s, nil
}

func (s *WinPipeServer) Stop() {
	if s == nil {
		return
	}
	procSetEvent.Call(s.stopEv)
	select {
	case <-s.doneCh:
	case <-time.After(3 * time.Second):
	}
	CloseWinHandle(s.hPipe)
	CloseWinHandle(s.stopEv)
}

func (s *WinPipeServer) serveLoop() {
	defer close(s.doneCh)
	connEv, _, err := procCreateEventW.Call(0, 1, 0, 0)
	if connEv == 0 || err == nil && connEv == 0 {
		return
	}
	defer procCloseHandle.Call(connEv)

	for {
		if w, _, _ := procWaitForSingleObject.Call(s.stopEv, 0); w == winWaitObject0 {
			return
		}
		var ov winOverlapped
		ov.HEvent = connEv
		procResetEvent.Call(connEv)
		r1, _, e := procConnectNamedPipe.Call(s.hPipe, uintptr(unsafe.Pointer(&ov)))
		connected := r1 != 0
		if !connected {
			errno, _ := e.(syscall.Errno)
			if errno == winErrPipeConn {
				connected = true
			} else if errno == winErrIOPending {
				handles := [2]uintptr{connEv, s.stopEv}
				w, _, _ := procWaitForMultipleObjs.Call(2, uintptr(unsafe.Pointer(&handles[0])), 0, winWaitInfinite)
				if w == winWaitObject0 {
					var dummy uint32
					r2, _, _ := procGetOverlappedResult.Call(s.hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&dummy)), 1)
					connected = r2 != 0
				} else {
					procCancelIoEx.Call(s.hPipe, uintptr(unsafe.Pointer(&ov)))
					var dummy uint32
					procGetOverlappedResult.Call(s.hPipe, uintptr(unsafe.Pointer(&ov)), uintptr(unsafe.Pointer(&dummy)), 1)
					return
				}
			} else {
				time.Sleep(50 * time.Millisecond)
				continue
			}
		}
		if connected {
			s.serveOne()
			procDisconnectNamedPipe.Call(s.hPipe)
		}
	}
}

func (s *WinPipeServer) serveOne() {
	greet, issuedAt := s.engine.IssueGreeting()
	gBytes, err := json.Marshal(greet)
	if err != nil {
		return
	}
	if err := writeFramed(s.hPipe, gBytes, 3*time.Second, s.stopEv); err != nil {
		return
	}
	hdr, err := overlappedReadExact(s.hPipe, 4, 5*time.Second, s.stopEv)
	if err != nil {
		return
	}
	frameLen := binary.BigEndian.Uint32(hdr)
	if err := s.engine.CheckFrameLength(frameLen); err != nil {
		errBytes, _ := json.Marshal(PipeResponse{
			OK:                false,
			ProtocolVersion:   SupervisorProtocolVersion,
			SupervisorVersion: SupervisorVersion,
			Error:             err.Error(),
			Detail:            "帧长度超过 64 KiB 安全上限或为零",
		})
		_ = writeFramed(s.hPipe, errBytes, 2*time.Second, s.stopEv)
		procFlushFileBuffers.Call(s.hPipe)
		return
	}
	payload, err := overlappedReadExact(s.hPipe, int(frameLen), 5*time.Second, s.stopEv)
	if err != nil {
		return
	}
	callerSID, err := getPipeClientSID(s.hPipe)
	if err != nil {
		callerSID = ""
	}
	resp := s.engine.HandleRequest(callerSID, greet.Challenge, issuedAt, payload)
	rBytes, err := json.Marshal(resp)
	if err != nil {
		return
	}
	_ = writeFramed(s.hPipe, rBytes, 3*time.Second, s.stopEv)
	procFlushFileBuffers.Call(s.hPipe)
}

// DialWinPipe connects to a local Win32 Named Pipe with SECURITY_IMPERSONATION.
func DialWinPipe(pipeName string, timeout time.Duration) (uintptr, error) {
	pName, err := syscall.UTF16PtrFromString(pipeName)
	if err != nil {
		return 0, err
	}
	deadline := time.Now().Add(timeout)
	for {
		h, _, e := procCreateFileW.Call(
			uintptr(unsafe.Pointer(pName)),
			winGenericRead|winGenericWrite,
			0,
			0,
			winOpenExisting,
			winFileFlagOverlapped|winSecSQOSPresent|winSecImpersonation,
			0,
		)
		if h != winInvalidHandle && h != 0 {
			return h, nil
		}
		errno, _ := e.(syscall.Errno)
		if errno == winErrPipeBusy && time.Now().Before(deadline) {
			rem := time.Until(deadline)
			ms := uint32(rem.Milliseconds())
			if ms > 300 {
				ms = 300
			}
			if ms < 30 {
				ms = 30
			}
			procWaitNamedPipeW.Call(uintptr(unsafe.Pointer(pName)), uintptr(ms))
			continue
		}
		if errno == winErrAccessDenied {
			return 0, errors.New("access_denied")
		}
		return 0, fmt.Errorf("pipe_unreachable: %w", e)
	}
}

func PipeRoundTripRaw(pipeName string, timeout time.Duration, buildReq func(greeting []byte) ([]byte, uint32, error)) ([]byte, error) {
	deadline := time.Now().Add(timeout)
	var h uintptr
	var hdr []byte
	var err error
	for attempt := 0; attempt < 3; attempt++ {
		rem := time.Until(deadline)
		if rem <= 0 {
			return nil, errors.New("pipe_timeout")
		}
		h, err = DialWinPipe(pipeName, rem)
		if err != nil {
			return nil, err
		}
		hdr, err = overlappedReadExact(h, 4, time.Until(deadline), 0)
		if err == nil {
			break
		}
		procCloseHandle.Call(h)
		if !errors.Is(err, io.EOF) || attempt == 2 {
			return nil, err
		}
		time.Sleep(30 * time.Millisecond)
	}
	defer procCloseHandle.Call(h)

	gLen := binary.BigEndian.Uint32(hdr)
	if gLen == 0 || gLen > MaxPipeFrameBytes {
		return nil, fmt.Errorf("bad_greeting_len:%d", gLen)
	}
	gBody, err := overlappedReadExact(h, int(gLen), timeout, 0)
	if err != nil {
		return nil, err
	}
	reqBytes, overrideLen, err := buildReq(gBody)
	if err != nil {
		return nil, err
	}
	if overrideLen > MaxPipeFrameBytes {
		hBuf := make([]byte, 4)
		binary.BigEndian.PutUint32(hBuf, overrideLen)
		if err := overlappedWriteAll(h, hBuf, timeout, 0); err != nil {
			return nil, err
		}
	} else {
		if err := writeFramed(h, reqBytes, timeout, 0); err != nil {
			return nil, err
		}
	}
	rHdr, err := overlappedReadExact(h, 4, timeout, 0)
	if err != nil {
		return nil, err
	}
	rLen := binary.BigEndian.Uint32(rHdr)
	if rLen == 0 || rLen > MaxPipeFrameBytes {
		return nil, fmt.Errorf("bad_response_len:%d", rLen)
	}
	return overlappedReadExact(h, int(rLen), timeout, 0)
}
