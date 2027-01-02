package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type gatewayTokenFile struct {
	ProtocolVersion int    `json:"protocol_version"`
	ControlToken    string `json:"control_token"`
	PipeName        string `json:"pipe_name"`
	InstanceID      string `json:"instance_id"`
	GenerationID    string `json:"generation_id"`
	PID             int    `json:"pid"`
	CreationTime    string `json:"creation_time"`
	Port            int    `json:"port"`
	Version         string `json:"version"`
}

func computeGatewayControlMAC(token, challenge, reqID, action, targetInst, targetGen string) string {
	msg := strings.Join([]string{"1", challenge, reqID, action, targetInst, targetGen}, "|")
	mac := hmac.New(sha256.New, []byte(token))
	mac.Write([]byte(msg))
	return hex.EncodeToString(mac.Sum(nil))
}

// CallGatewayPipe talks directly to WIN2's protected Gateway Named Pipe (status/drain/shutdown).
func CallGatewayPipe(root, action string, extra map[string]any, timeout time.Duration) (map[string]any, error) {
	raw, err := os.ReadFile(filepath.Join(root, "control.token"))
	if err != nil {
		return nil, fmt.Errorf("gateway_control_token_missing: %w", err)
	}
	var tok gatewayTokenFile
	if err := json.Unmarshal(raw, &tok); err != nil {
		return nil, fmt.Errorf("gateway_control_token_invalid: %w", err)
	}
	pName := tok.PipeName
	if pName == "" {
		sid, _ := GetCurrentUserSID()
		pName = GatewayPipeName(sid, root)
	}
	respBytes, err := PipeRoundTripRaw(pName, timeout, func(greetRaw []byte) ([]byte, uint32, error) {
		var greet struct {
			Challenge string `json:"challenge"`
		}
		if err := json.Unmarshal(greetRaw, &greet); err != nil {
			return nil, 0, err
		}
		reqID := RandomHex(8)
		mac := computeGatewayControlMAC(tok.ControlToken, greet.Challenge, reqID, action, tok.InstanceID, tok.GenerationID)
		req := map[string]any{
			"protocol_version":  1,
			"challenge":         greet.Challenge,
			"request_id":        reqID,
			"action":            action,
			"target_instance":   tok.InstanceID,
			"target_generation": tok.GenerationID,
			"mac":               mac,
		}
		for k, v := range extra {
			req[k] = v
		}
		b, err := json.Marshal(req)
		return b, uint32(len(b)), err
	})
	if err != nil {
		return nil, err
	}
	var out map[string]any
	if err := json.Unmarshal(respBytes, &out); err != nil {
		return nil, err
	}
	if ok, _ := out["ok"].(bool); !ok {
		errCode, _ := out["error"].(string)
		return out, fmt.Errorf("gateway_pipe_error:%s", errCode)
	}
	return out, nil
}

// LocalDirectHTTPClient strictly bypasses any enterprise HTTP(S)_PROXY (AC-29c / WIN4).
func LocalDirectHTTPClient(timeout time.Duration) *http.Client {
	return &http.Client{
		Timeout: timeout,
		Transport: &http.Transport{
			Proxy: nil, // 严禁本机健康检查经过企业代理
			DialContext: (&net.Dialer{
				Timeout: timeout,
			}).DialContext,
		},
	}
}

func ProbeLocalHealthz(port int, timeout time.Duration) error {
	cli := LocalDirectHTTPClient(timeout)
	resp, err := cli.Get(fmt.Sprintf("http://127.0.0.1:%d/healthz", port))
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("healthz_http_%d", resp.StatusCode)
	}
	return nil
}

func ProbeLocalStatus(port int, timeout time.Duration) (map[string]any, error) {
	cli := LocalDirectHTTPClient(timeout)
	resp, err := cli.Get(fmt.Sprintf("http://127.0.0.1:%d/api/status", port))
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("status_http_%d", resp.StatusCode)
	}
	var out map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, err
	}
	return out, nil
}

func PortListening(port int) bool {
	c, err := net.DialTimeout("tcp", fmt.Sprintf("127.0.0.1:%d", port), 300*time.Millisecond)
	if err != nil {
		return false
	}
	_ = c.Close()
	return true
}

type SupervisorTokenRecord struct {
	ProtocolVersion   int    `json:"protocol_version"`
	SupervisorVersion string `json:"supervisor_version"`
	ControlToken      string `json:"control_token"`
	PipeName          string `json:"pipe_name"`
	InstanceID        string `json:"instance_id"`
	PID               int    `json:"pid"`
	SID               string `json:"sid"`
	Root              string `json:"root"`
}

// CallSupervisorPipe connects to the running Supervisor's protected Named Pipe.
func CallSupervisorPipe(root, action, requestID, expectedInst string, params map[string]any, timeout time.Duration, overrideFrameLen uint32) (*PipeResponse, error) {
	raw, err := os.ReadFile(SupervisorTokenPath(root))
	if err != nil {
		return nil, errors.New("supervisor_not_running")
	}
	var tok SupervisorTokenRecord
	if err := json.Unmarshal(raw, &tok); err != nil {
		return nil, errors.New("supervisor_token_invalid")
	}
	pName := tok.PipeName
	if pName == "" {
		sid, _ := GetCurrentUserSID()
		pName = SupervisorPipeName(sid, root)
	}
	if requestID == "" {
		requestID = RandomHex(10)
	}
	respBytes, err := PipeRoundTripRaw(pName, timeout, func(greetRaw []byte) ([]byte, uint32, error) {
		var greet PipeGreeting
		if err := json.Unmarshal(greetRaw, &greet); err != nil {
			return nil, 0, err
		}
		pDigest := CanonicalParamsDigest(params)
		mac := ComputeRequestMAC(tok.ControlToken, greet.Challenge, requestID, action, expectedInst, pDigest)
		req := PipeRequest{
			ProtocolVersion:  SupervisorProtocolVersion,
			Challenge:        greet.Challenge,
			RequestID:        requestID,
			Action:           action,
			ExpectedInstance: expectedInst,
			Params:           params,
			MAC:              mac,
		}
		b, err := json.Marshal(req)
		if overrideFrameLen > MaxPipeFrameBytes {
			return b, overrideFrameLen, err
		}
		return b, uint32(len(b)), err
	})
	if err != nil {
		return nil, err
	}
	var out PipeResponse
	if err := json.Unmarshal(respBytes, &out); err != nil {
		return nil, err
	}
	return &out, nil
}
