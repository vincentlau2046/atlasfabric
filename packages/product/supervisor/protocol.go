package main

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"
)

const (
	SupervisorProtocolVersion = 1
	MaxPipeFrameBytes         = 65536 // 64 KiB 帧上限，分配前拦截
	ChallengeTTL              = 15 * time.Second
	MaxChallengeHistory       = 1024
	MaxIdempotencyHistory     = 256
)

// SupervisorVersion is pinned per release and reported in handshake/status.
var SupervisorVersion = "0.1.85"

var SupportedActions = []string{
	"handshake",
	"status",
	"start",
	"stop",
	"restart",
	"reset",
	"logs",
	"enter_maintenance",
	"switch_generation",
	"exit_maintenance",
	"shutdown",
}

var mutatingActions = map[string]bool{
	"start":             true,
	"stop":              true,
	"restart":           true,
	"reset":             true,
	"enter_maintenance": true,
	"switch_generation": true,
	"exit_maintenance":  true,
	"shutdown":          true,
}

var forbiddenParamKeys = map[string]bool{
	"python_path": true,
	"exe_path":    true,
	"command":     true,
	"argv":        true,
	"shell":       true,
	"binary":      true,
}

type Capabilities struct {
	ProtocolRange    []int    `json:"protocol_range"`
	Actions          []string `json:"actions"`
	Maintenance      bool     `json:"maintenance"`
	GenerationSwitch bool     `json:"generation_switch"`
	Shutdown         bool     `json:"shutdown"`
	Autostart        bool     `json:"autostart"`
	Tray             bool     `json:"tray"`
}

func CurrentCapabilities() Capabilities {
	return Capabilities{
		ProtocolRange:    []int{SupervisorProtocolVersion, SupervisorProtocolVersion},
		Actions:          append([]string(nil), SupportedActions...),
		Maintenance:      true,
		GenerationSwitch: true, // WIN5 开放切代能力（phase-7.md 升级实证分层）
		Shutdown:         true,
		Autostart:        true,
		Tray:             true,
	}
}

type PipeGreeting struct {
	ProtocolVersion   int          `json:"protocol_version"`
	SupervisorVersion string       `json:"supervisor_version"`
	Challenge         string       `json:"challenge"`
	InstanceID        string       `json:"instance_id"`
	Capabilities      Capabilities `json:"capabilities"`
}

type PipeRequest struct {
	ProtocolVersion  int            `json:"protocol_version"`
	Challenge        string         `json:"challenge"`
	RequestID        string         `json:"request_id"`
	Action           string         `json:"action"`
	ExpectedInstance string         `json:"expected_instance,omitempty"`
	Params           map[string]any `json:"params,omitempty"`
	MAC              string         `json:"mac"`
}

type PipeResponse struct {
	OK                bool           `json:"ok"`
	ProtocolVersion   int            `json:"protocol_version"`
	SupervisorVersion string         `json:"supervisor_version"`
	Error             string         `json:"error,omitempty"`
	Detail            string         `json:"detail,omitempty"`
	RequestID         string         `json:"request_id,omitempty"`
	Replayed          bool           `json:"replayed,omitempty"`
	InProgress        bool           `json:"in_progress,omitempty"`
	Data              map[string]any `json:"data,omitempty"`
}

func ComputeRequestMAC(token, challenge, requestID, action, expectedInstance, paramsDigest string) string {
	msg := strings.Join([]string{
		fmt.Sprintf("%d", SupervisorProtocolVersion),
		challenge,
		requestID,
		action,
		expectedInstance,
		paramsDigest,
	}, "|")
	mac := hmac.New(sha256.New, []byte(token))
	mac.Write([]byte(msg))
	return hex.EncodeToString(mac.Sum(nil))
}

func CanonicalParamsDigest(params map[string]any) string {
	if len(params) == 0 {
		return hashHex16("{}")
	}
	b, err := json.Marshal(params) // Go encoding/json deterministically sorts map keys
	if err != nil {
		return hashHex16("{}")
	}
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])[:16]
}

func RandomHex(nBytes int) string {
	b := make([]byte, nBytes)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

type idempotencyRecord struct {
	intentDigest string
	done         bool
	resp         PipeResponse
}

type ActionHandler func(req PipeRequest) (map[string]any, string, string)

type ProtocolEngine struct {
	mu             sync.Mutex
	token          string
	expectedSID    string
	instanceID     string
	handler        ActionHandler
	clock          Clock
	usedChallenges map[string]time.Time
	challengeOrder []string
	idemp          map[string]*idempotencyRecord
	idempOrder     []string
}

func NewProtocolEngine(token, expectedSID, instanceID string, handler ActionHandler, clock Clock) *ProtocolEngine {
	if clock == nil {
		clock = realClock{}
	}
	return &ProtocolEngine{
		token:          token,
		expectedSID:    strings.ToUpper(strings.TrimSpace(expectedSID)),
		instanceID:     instanceID,
		handler:        handler,
		clock:          clock,
		usedChallenges: make(map[string]time.Time),
		idemp:          make(map[string]*idempotencyRecord),
	}
}

func (e *ProtocolEngine) CheckFrameLength(n uint32) error {
	if n == 0 {
		return errors.New("invalid_frame_length")
	}
	if n > MaxPipeFrameBytes {
		return errors.New("frame_too_large")
	}
	return nil
}

func (e *ProtocolEngine) IssueGreeting() (PipeGreeting, time.Time) {
	return PipeGreeting{
		ProtocolVersion:   SupervisorProtocolVersion,
		SupervisorVersion: SupervisorVersion,
		Challenge:         RandomHex(16),
		InstanceID:        e.instanceID,
		Capabilities:      CurrentCapabilities(),
	}, e.clock.Now()
}

func (e *ProtocolEngine) HandleRequest(callerSID, issuedChallenge string, issuedAt time.Time, raw []byte) PipeResponse {
	mkErr := func(code, detail string) PipeResponse {
		return PipeResponse{
			OK:                false,
			ProtocolVersion:   SupervisorProtocolVersion,
			SupervisorVersion: SupervisorVersion,
			Error:             code,
			Detail:            detail,
		}
	}

	if len(raw) > MaxPipeFrameBytes {
		return mkErr("frame_too_large", "请求超出 64 KiB 上限")
	}
	cSID := strings.ToUpper(strings.TrimSpace(callerSID))
	if cSID == "" || cSID != e.expectedSID {
		return mkErr("caller_sid_mismatch", "拒绝跨用户或未知 SID 连接")
	}

	var req PipeRequest
	if err := json.Unmarshal(raw, &req); err != nil {
		return mkErr("invalid_json", "请求体不是合法 JSON")
	}
	if req.ProtocolVersion != SupervisorProtocolVersion {
		return mkErr("protocol_incompatible", fmt.Sprintf("不兼容协议版本 %d（要求 %d）", req.ProtocolVersion, SupervisorProtocolVersion))
	}
	if req.RequestID == "" || len(req.RequestID) > 128 {
		return mkErr("invalid_request_id", "缺少或非法 request_id")
	}

	// 单次挑战与防重放核验
	now := e.clock.Now()
	e.mu.Lock()
	if _, replayed := e.usedChallenges[req.Challenge]; replayed {
		e.mu.Unlock()
		return mkErr("replay_detected", "挑战值已消费，拒绝重放")
	}
	if req.Challenge == "" || !hmac.Equal([]byte(req.Challenge), []byte(issuedChallenge)) {
		e.mu.Unlock()
		return mkErr("challenge_mismatch", "挑战值不匹配")
	}
	if now.Sub(issuedAt) > ChallengeTTL {
		e.mu.Unlock()
		return mkErr("challenge_expired", "挑战已过期")
	}
	e.usedChallenges[req.Challenge] = now
	e.challengeOrder = append(e.challengeOrder, req.Challenge)
	for len(e.challengeOrder) > MaxChallengeHistory {
		oldest := e.challengeOrder[0]
		e.challengeOrder = e.challengeOrder[1:]
		delete(e.usedChallenges, oldest)
	}
	e.mu.Unlock()

	// 动作白名单与禁止任意程序路径参数
	allowed := false
	for _, a := range SupportedActions {
		if a == req.Action {
			allowed = true
			break
		}
	}
	if !allowed {
		return mkErr("unknown_action", fmt.Sprintf("不支持的动作 %q", req.Action))
	}
	for k := range req.Params {
		if forbiddenParamKeys[strings.ToLower(k)] {
			return mkErr("forbidden_parameter", fmt.Sprintf("禁止传入任意程序路径参数 %q", k))
		}
	}

	// 控制令牌 HMAC 签名核验
	paramsDigest := CanonicalParamsDigest(req.Params)
	expectedMAC := ComputeRequestMAC(e.token, req.Challenge, req.RequestID, req.Action, req.ExpectedInstance, paramsDigest)
	if req.MAC == "" || !hmac.Equal([]byte(strings.ToLower(req.MAC)), []byte(expectedMAC)) {
		return mkErr("auth_failed", "控制令牌 HMAC 核验失败")
	}
	if req.ExpectedInstance != "" && !hmac.Equal([]byte(req.ExpectedInstance), []byte(e.instanceID)) {
		return mkErr("instance_mismatch", "目标宿主实例标识不匹配")
	}

	if req.Action == "handshake" {
		return PipeResponse{
			OK:                true,
			ProtocolVersion:   SupervisorProtocolVersion,
			SupervisorVersion: SupervisorVersion,
			RequestID:         req.RequestID,
			Data: map[string]any{
				"instance_id":  e.instanceID,
				"capabilities": CurrentCapabilities(),
			},
		}
	}

	// 变更动作按 request_id 幂等（同键同意图返回原结果，同键异意图拒绝，执行中返回 in_progress）
	isMut := mutatingActions[req.Action]
	intentDigest := hashHex16(req.Action + "|" + paramsDigest)
	if isMut {
		e.mu.Lock()
		if rec, ok := e.idemp[req.RequestID]; ok {
			if rec.intentDigest != intentDigest {
				e.mu.Unlock()
				return mkErr("idempotency_conflict", "同 request_id 携带不同动作或参数，拒绝执行")
			}
			if !rec.done {
				e.mu.Unlock()
				return PipeResponse{
					OK:                true,
					ProtocolVersion:   SupervisorProtocolVersion,
					SupervisorVersion: SupervisorVersion,
					RequestID:         req.RequestID,
					InProgress:        true,
				}
			}
			cached := rec.resp
			cached.Replayed = true
			e.mu.Unlock()
			return cached
		}
		rec := &idempotencyRecord{intentDigest: intentDigest, done: false}
		e.idemp[req.RequestID] = rec
		e.idempOrder = append(e.idempOrder, req.RequestID)
		for len(e.idempOrder) > MaxIdempotencyHistory {
			oldest := e.idempOrder[0]
			e.idempOrder = e.idempOrder[1:]
			delete(e.idemp, oldest)
		}
		e.mu.Unlock()
	}

	data, errCode, errDetail := e.handler(req)
	var resp PipeResponse
	if errCode != "" {
		resp = PipeResponse{
			OK:                false,
			ProtocolVersion:   SupervisorProtocolVersion,
			SupervisorVersion: SupervisorVersion,
			RequestID:         req.RequestID,
			Error:             errCode,
			Detail:            errDetail,
			Data:              data,
		}
	} else {
		resp = PipeResponse{
			OK:                true,
			ProtocolVersion:   SupervisorProtocolVersion,
			SupervisorVersion: SupervisorVersion,
			RequestID:         req.RequestID,
			Data:              data,
		}
	}

	if isMut {
		e.mu.Lock()
		if rec, ok := e.idemp[req.RequestID]; ok && rec.intentDigest == intentDigest {
			rec.done = true
			rec.resp = resp
		}
		e.mu.Unlock()
	}
	return resp
}
