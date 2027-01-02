package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sync"
	"time"
)

const (
	DefaultMaxLogBytes = 5 * 1024 * 1024 // 5 MiB per file (phase-7.md WIN3)
	DefaultMaxLogFiles = 3               // up to 3 rolling files
)

var (
	reSkSecret     = regexp.MustCompile(`sk-[A-Za-z0-9._-]{6,}`)
	reBearerSecret = regexp.MustCompile(`(?i)Bearer\s+\S+`)
	reHexSecret    = regexp.MustCompile(`\b[A-Fa-f0-9]{32,}\b`)
	reProxyCred    = regexp.MustCompile(`(https?://)([^/@\s:]+):([^/@\s]+)@`)
)

// RedactText strips secret-like tokens and proxy credentials from any log line.
func RedactText(s string) string {
	s = reProxyCred.ReplaceAllString(s, "${1}[REDACTED]:[REDACTED]@")
	s = reSkSecret.ReplaceAllString(s, "[REDACTED]")
	s = reBearerSecret.ReplaceAllString(s, "Bearer [REDACTED]")
	s = reHexSecret.ReplaceAllString(s, "[REDACTED]")
	return s
}

type LogEntry struct {
	TS         string `json:"ts"`
	Level      string `json:"level"`
	Event      string `json:"event"`
	Reason     string `json:"reason,omitempty"`
	State      string `json:"state,omitempty"`
	Generation int    `json:"generation,omitempty"`
	Count      int    `json:"count,omitempty"`
	Detail     string `json:"detail,omitempty"`
}

// RollingLogger writes sanitized JSONL logs with strict size & file count bounds.
type RollingLogger struct {
	mu       sync.Mutex
	path     string
	maxBytes int64
	maxFiles int
	sid      string
}

func NewRollingLogger(path string, maxBytes int64, maxFiles int, sid string) *RollingLogger {
	if maxBytes <= 0 {
		maxBytes = DefaultMaxLogBytes
	}
	if maxFiles < 1 {
		maxFiles = DefaultMaxLogFiles
	}
	return &RollingLogger{
		path:     path,
		maxBytes: maxBytes,
		maxFiles: maxFiles,
		sid:      sid,
	}
}

func (l *RollingLogger) Log(level, event, reason, state string, generation, count int, detail string) {
	if l == nil || l.path == "" {
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()

	entry := LogEntry{
		TS:         time.Now().UTC().Format(time.RFC3339),
		Level:      level,
		Event:      event,
		Reason:     RedactText(reason),
		State:      state,
		Generation: generation,
		Count:      count,
		Detail:     RedactText(detail),
	}
	line, err := json.Marshal(entry)
	if err != nil {
		return
	}
	line = append(line, '\n')

	_ = os.MkdirAll(filepath.Dir(l.path), 0o700)
	if st, err := os.Stat(l.path); err == nil && st.Size()+int64(len(line)) > l.maxBytes {
		l.rotateLocked()
	}
	f, err := os.OpenFile(l.path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return
	}
	_, _ = f.Write(line)
	_ = f.Close()
	if l.sid != "" {
		_ = RestrictPathACL(l.path, l.sid)
	}
}

func (l *RollingLogger) rotateLocked() {
	// Keep l.maxFiles total: current + .(1..maxFiles-1)
	if l.maxFiles <= 1 {
		_ = os.Remove(l.path)
		return
	}
	oldest := fmt.Sprintf("%s.%d", l.path, l.maxFiles-1)
	_ = os.Remove(oldest)
	for i := l.maxFiles - 2; i >= 1; i-- {
		src := fmt.Sprintf("%s.%d", l.path, i)
		dst := fmt.Sprintf("%s.%d", l.path, i+1)
		_ = os.Rename(src, dst)
	}
	_ = os.Rename(l.path, fmt.Sprintf("%s.1", l.path))
}

func (l *RollingLogger) Tail(limit int) []string {
	if l == nil || l.path == "" {
		return nil
	}
	if limit <= 0 {
		limit = 50
	}
	if limit > 500 {
		limit = 500
	}
	l.mu.Lock()
	defer l.mu.Unlock()

	f, err := os.Open(l.path)
	if err != nil {
		return nil
	}
	defer f.Close()

	var lines []string
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 16*1024), 64*1024)
	for sc.Scan() {
		lines = append(lines, RedactText(sc.Text()))
	}
	if len(lines) > limit {
		lines = lines[len(lines)-limit:]
	}
	return lines
}
