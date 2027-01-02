#!/usr/bin/env bash
# 确定性交叉编译 Windows x64 Go Supervisor（Phase 7 WIN3，零外部依赖）。
# 产物落位 contrib/windows/af-supervisor.exe，并同步产出 .sha256 与 .build-info.json。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../../.." && pwd)"
SRC_DIR="$ROOT_DIR/packages/product/supervisor"
OUT_DIR="$ROOT_DIR/contrib/windows"
OUT_BIN="$OUT_DIR/af-supervisor.exe"

GO_BIN="${GO_BIN:-$(command -v go || echo "$HOME/.local/bin/go")}"
if [ ! -x "$GO_BIN" ]; then
  echo "ERROR: go toolchain not found (set GO_BIN)" >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
(
  cd "$SRC_DIR"
  GOPROXY=off "$GO_BIN" test -v ./...
  GOPROXY=off CGO_ENABLED=0 GOOS=windows GOARCH=amd64 \
    "$GO_BIN" build -trimpath -ldflags="-s -w -buildid=" -o "$OUT_BIN" .
)

SHA=$(shasum -a 256 "$OUT_BIN" | awk '{print $1}')
printf '%s  contrib/windows/af-supervisor.exe\n' "$SHA" > "$OUT_BIN.sha256"
GO_VER=$("$GO_BIN" version)

cat > "$OUT_BIN.build-info.json" <<EOF
{
  "artifact": "contrib/windows/af-supervisor.exe",
  "sha256": "$SHA",
  "source_dir": "packages/product/supervisor",
  "compiler": "$GO_VER",
  "command": "GOPROXY=off CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags=\"-s -w -buildid=\" -o contrib/windows/af-supervisor.exe .",
  "target": "windows/amd64",
  "platform": "win32-x64",
  "format": "pe",
  "protocol_version": 1,
  "supervisor_version": "0.1.83",
  "date": "2027-01-02"
}
EOF

echo "BUILT: $OUT_BIN"
echo "SHA256: $SHA"
