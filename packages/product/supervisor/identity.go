package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
)

var genIDRegexp = regexp.MustCompile(`^[A-Za-z0-9._-]{1,128}$`)

// NormalizeRootIdentity canonicalizes a root path identically to win_platform.py.
func NormalizeRootIdentity(root string) string {
	p := root
	if realP, err := filepath.EvalSymlinks(p); err == nil {
		p = realP
	} else if absP, err := filepath.Abs(p); err == nil {
		p = absP
	}
	if strings.HasPrefix(p, `\\?\UNC\`) {
		p = `\\` + p[8:]
	} else if strings.HasPrefix(p, `\\?\`) {
		p = p[4:]
	}
	p = filepath.Clean(p)
	if runtime.GOOS == "windows" {
		p = strings.ToLower(p)
		if len(p) > 3 {
			p = strings.TrimRight(p, `\/`)
		}
	} else if len(p) > 1 {
		p = strings.TrimRight(p, "/")
	}
	return p
}

func NormalizeExePath(p string) string {
	s := strings.TrimSpace(p)
	if s == "" {
		return ""
	}
	if strings.HasPrefix(s, `\\?\`) {
		s = s[4:]
	}
	s = filepath.Clean(s)
	if runtime.GOOS == "windows" {
		return strings.ToLower(s)
	}
	return s
}

func hashHex16(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])[:16]
}

func SIDHash(sid string) string {
	return hashHex16(strings.ToUpper(strings.TrimSpace(sid)))
}

func RootHash(root string) string {
	return hashHex16(NormalizeRootIdentity(root))
}

func SupervisorMutexName(sid, root string) string {
	return fmt.Sprintf(`Local\AtlasFabric-sup-%s-%s`, SIDHash(sid), RootHash(root))
}

func SupervisorPipeName(sid, root string) string {
	return fmt.Sprintf(`\\.\pipe\atlasfabric-sup-%s-%s`, SIDHash(sid), RootHash(root))
}

func GatewayPipeName(sid, root string) string {
	return fmt.Sprintf(`\\.\pipe\atlasfabric-gw-%s-%s`, SIDHash(sid), RootHash(root))
}

func SupervisorTokenPath(root string) string {
	return filepath.Join(root, "state", "supervisor.token")
}

func SupervisorStatePath(root string) string {
	return filepath.Join(root, "state", "supervisor-state.json")
}

func SupervisorLogPath(root string) string {
	return filepath.Join(root, "logs", "supervisor.log")
}

func AutostartTaskName(sid, root string) string {
	return fmt.Sprintf("AtlasFabric-Logon-%s-%s", SIDHash(sid), RootHash(root))
}

func AutostartStatePath(root string) string {
	return filepath.Join(root, "state", "autostart.json")
}

func TrayQuitEventName(sid, root string) string {
	return fmt.Sprintf(`Local\AtlasFabric-tray-quit-%s-%s`, SIDHash(sid), RootHash(root))
}

type ActiveGeneration struct {
	ID          string
	Version     string
	Digest      string
	Dir         string
	PythonPath  string
	GatewayDir  string
	ConsolePath string
}

type activeJSON struct {
	SchemaVersion int `json:"schema_version"`
	Current       *struct {
		ID       string `json:"id"`
		Version  string `json:"version"`
		Digest   string `json:"digest"`
		Platform string `json:"platform"`
	} `json:"current"`
}

type manifestJSON struct {
	ID            string `json:"id"`
	Version       string `json:"version"`
	Digest        string `json:"digest"`
	Platform      string `json:"platform"`
	ConsoleSHA256 string `json:"console_sha256"`
}

// ResolveGenerationByID strictly resolves and verifies a specific generation directory under <root>/runtime/versions/<id>.
// Never accepts arbitrary executable paths from external callers.
func ResolveGenerationByID(root, id string) (*ActiveGeneration, error) {
	if !genIDRegexp.MatchString(id) {
		return nil, fmt.Errorf("invalid_generation_id: %q", id)
	}
	genDir := filepath.Join(root, "runtime", "versions", id)
	if _, err := os.Stat(filepath.Join(genDir, ".complete")); err != nil {
		return nil, fmt.Errorf("incomplete_generation: %s", id)
	}
	mRaw, err := os.ReadFile(filepath.Join(genDir, "manifest.json"))
	if err != nil {
		return nil, fmt.Errorf("manifest_missing: %w", err)
	}
	var mf manifestJSON
	if err := json.Unmarshal(mRaw, &mf); err != nil || mf.ID != id || mf.Platform != "win32-x64" {
		return nil, errors.New("manifest_invalid")
	}
	pyPath := filepath.Join(genDir, "python", "python.exe")
	gwDir := filepath.Join(genDir, "gateway")
	gwServer := filepath.Join(gwDir, "atlasfabric_gateway", "server.py")
	consPath := filepath.Join(genDir, "console", "index.html")
	for _, p := range []string{pyPath, gwServer, consPath} {
		if st, err := os.Stat(p); err != nil || st.IsDir() {
			return nil, fmt.Errorf("generation_asset_missing: %s", p)
		}
	}
	if mf.ConsoleSHA256 != "" {
		cBytes, err := os.ReadFile(consPath)
		if err != nil {
			return nil, fmt.Errorf("console_read_failed: %w", err)
		}
		sum := sha256.Sum256(cBytes)
		if hex.EncodeToString(sum[:]) != strings.ToLower(mf.ConsoleSHA256) {
			return nil, errors.New("console_sha_mismatch")
		}
	}
	return &ActiveGeneration{
		ID:          id,
		Version:     mf.Version,
		Digest:      mf.Digest,
		Dir:         genDir,
		PythonPath:  pyPath,
		GatewayDir:  gwDir,
		ConsolePath: consPath,
	}, nil
}

// ResolveActiveGeneration strictly resolves the verified active runtime generation under root.
// Never accepts arbitrary executable paths from external callers.
func ResolveActiveGeneration(root string) (*ActiveGeneration, error) {
	activePath := filepath.Join(root, "runtime", "active.json")
	raw, err := os.ReadFile(activePath)
	if err != nil {
		return nil, fmt.Errorf("active_missing: %w", err)
	}
	var act activeJSON
	if err := json.Unmarshal(raw, &act); err != nil || act.Current == nil {
		return nil, errors.New("active_invalid")
	}
	return ResolveGenerationByID(root, act.Current.ID)
}

type ProcessInfo struct {
	State        string `json:"state"` // alive | dead | unknown
	Reason       string `json:"reason,omitempty"`
	PID          int    `json:"pid"`
	CreationTime string `json:"creation_time,omitempty"`
	SID          string `json:"sid,omitempty"`
	ExePath      string `json:"exe_path,omitempty"`
	ExitCode     int    `json:"exit_code,omitempty"`
}

func IdentityMatches(obs, exp ProcessInfo) (bool, string) {
	if obs.State != "alive" {
		return false, "not_alive:" + obs.State
	}
	if obs.PID <= 0 || obs.PID != exp.PID {
		return false, "pid_mismatch"
	}
	if exp.CreationTime == "" || obs.CreationTime == "" || obs.CreationTime != exp.CreationTime {
		return false, "creation_time_mismatch"
	}
	if exp.SID == "" || obs.SID == "" || !strings.EqualFold(obs.SID, exp.SID) {
		return false, "sid_mismatch"
	}
	if exp.ExePath == "" || obs.ExePath == "" || NormalizeExePath(obs.ExePath) != NormalizeExePath(exp.ExePath) {
		return false, "exe_path_mismatch"
	}
	return true, "match"
}
