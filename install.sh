#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${SCRIPT_DIR}/.venv"
ASSETS_DIR="${SCRIPT_DIR}/assets"

SCRCPY_VERSION="v5.0.1"
SCRCPY_URL="https://github.com/Genymobile/scrcpy/releases/download/${SCRCPY_VERSION}/scrcpy-server-${SCRCPY_VERSION}"
SCRCPY_SHA256="764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536"
SCRCPY_JAR="${ASSETS_DIR}/scrcpy-server-${SCRCPY_VERSION}.jar"

LOCAL_BIN_DIR="${HOME}/.local/bin"
LOCAL_SHARE_DIR="${HOME}/.local/share"
PLATFORM_TOOLS_DIR="${LOCAL_SHARE_DIR}/tabdroid/platform-tools"
APPS_DIR="${LOCAL_SHARE_DIR}/applications"
ICONS_DIR="${LOCAL_SHARE_DIR}/icons/hicolor/scalable/apps"

info()  { printf "\033[1;34m[TabDroid]\033[0m %s\n" "$1"; }
ok()    { printf "\033[1;32m[완료]\033[0m %s\n" "$1"; }
warn()  { printf "\033[1;33m[안내]\033[0m %s\n" "$1"; }
error() { printf "\033[1;31m[오류]\033[0m %s\n" "$1" >&2; }

can_run_sudo() {
    if ! command -v sudo >/dev/null 2>&1; then
        return 1
    fi
    if sudo -n true 2>/dev/null; then
        return 0
    fi
    if [ -t 0 ]; then
        return 0
    fi
    return 1
}

download_file() {
    local url="$1"
    local dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 3 -o "$dest" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O "$dest" "$url"
    else
        error "curl 또는 wget이 필요합니다. 먼저 curl을 설치해 주세요."
        exit 1
    fi
}

find_adb() {
    if command -v adb >/dev/null 2>&1; then
        command -v adb
        return 0
    fi
    for candidate in \
        "${HOME}/.local/bin/adb" \
        "${HOME}/Android/Sdk/platform-tools/adb" \
        "${PLATFORM_TOOLS_DIR}/adb"; do
        if [ -x "$candidate" ]; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

check_system_packages() {
    info "시스템 환경 및 필수 패키지를 확인합니다..."
    if ! command -v python3 >/dev/null 2>&1; then
        error "python3가 설치되어 있지 않습니다. Python 3.10 이상을 설치해 주세요."
        exit 1
    fi

    local missing_pkgs=()
    if ! python3 -c "import ensurepip" >/dev/null 2>&1; then
        local py_ver
        py_ver="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
        missing_pkgs+=("python${py_ver}-venv")
    fi

    if command -v dpkg >/dev/null 2>&1; then
        for pkg in libxcb-cursor0 libegl1 libgl1 android-sdk-platform-tools-common; do
            if ! dpkg -s "$pkg" >/dev/null 2>&1; then
                missing_pkgs+=("$pkg")
            fi
        done
    fi

    if [ ${#missing_pkgs[@]} -gt 0 ] && command -v apt-get >/dev/null 2>&1; then
        if can_run_sudo; then
            info "누락된 시스템 패키지 설치 시도: ${missing_pkgs[*]}"
            if sudo apt-get update -qq && sudo apt-get install -y "${missing_pkgs[@]}"; then
                ok "시스템 패키지 설치 완료"
            else
                warn "일부 시스템 패키지 자동 설치에 실패했습니다: ${missing_pkgs[*]}"
                warn "필요 시 직접 실행: sudo apt install ${missing_pkgs[*]}"
            fi
        else
            warn "관리자 권한(sudo)을 사용할 수 없어 시스템 패키지 설치를 건너뜁니다."
            warn "USB 인식(udev) 또는 그래픽 런타임 문제가 있으면 아래 명령을 실행하세요:"
            warn "  sudo apt install ${missing_pkgs[*]}"
        fi
    fi

    if ! python3 -m venv --help >/dev/null 2>&1; then
        error "python3-venv 모듈이 없어 가상환경을 만들 수 없습니다."
        exit 1
    fi
}

ensure_adb() {
    info "ADB(Android Debug Bridge) 설치 여부를 확인합니다..."
    if adb_path="$(find_adb)"; then
        ok "ADB 확인됨: ${adb_path}"
        return 0
    fi

    info "ADB가 없어 Google 공식 Platform Tools를 다운로드합니다..."
    mkdir -p "${LOCAL_SHARE_DIR}/tabdroid" "${LOCAL_BIN_DIR}"
    local tmp_zip
    tmp_zip="$(mktemp /tmp/platform-tools.XXXXXX.zip)"
    download_file "https://dl.google.com/android/repository/platform-tools-latest-linux.zip" "$tmp_zip"

    if ! command -v unzip >/dev/null 2>&1; then
        python3 -m zipfile -e "$tmp_zip" "${LOCAL_SHARE_DIR}/tabdroid"
    else
        unzip -q -o "$tmp_zip" -d "${LOCAL_SHARE_DIR}/tabdroid"
    fi
    rm -f "$tmp_zip"

    chmod +x "${PLATFORM_TOOLS_DIR}/adb" "${PLATFORM_TOOLS_DIR}/fastboot" 2>/dev/null || true
    ln -sf "${PLATFORM_TOOLS_DIR}/adb" "${LOCAL_BIN_DIR}/adb"
    ok "ADB 설치 완료: ${PLATFORM_TOOLS_DIR}/adb"
}

ensure_scrcpy_server() {
    info "scrcpy-server (${SCRCPY_VERSION})를 확인합니다..."
    mkdir -p "${ASSETS_DIR}"

    if [ -f "${SCRCPY_JAR}" ]; then
        local existing_hash
        existing_hash="$(sha256sum "${SCRCPY_JAR}" | awk '{print $1}')"
        if [ "${existing_hash}" = "${SCRCPY_SHA256}" ]; then
            ok "scrcpy-server 체크섬 확인 완료"
            return 0
        fi
        warn "기존 scrcpy-server 체크섬이 일치하지 않아 다시 다운로드합니다."
    fi

    local tmp_jar
    tmp_jar="$(mktemp /tmp/scrcpy-server.XXXXXX.jar)"
    download_file "${SCRCPY_URL}" "${tmp_jar}"

    local downloaded_hash
    downloaded_hash="$(sha256sum "${tmp_jar}" | awk '{print $1}')"
    if [ "${downloaded_hash}" != "${SCRCPY_SHA256}" ]; then
        rm -f "${tmp_jar}"
        error "scrcpy-server SHA-256 검증 실패! (기대: ${SCRCPY_SHA256}, 실제: ${downloaded_hash})"
        exit 1
    fi

    mv "${tmp_jar}" "${SCRCPY_JAR}"
    chmod 644 "${SCRCPY_JAR}"
    ok "scrcpy-server 다운로드 및 무결성 검증 완료"
}

setup_venv_and_app() {
    info "Python 가상환경(.venv)을 구성하고 TabDroid를 설치합니다..."
    if [ ! -x "${VENV_DIR}/bin/pip" ]; then
        rm -rf "${VENV_DIR}"
        if python3 -c "import ensurepip" >/dev/null 2>&1; then
            python3 -m venv "${VENV_DIR}"
        else
            warn "ensurepip가 없어 --without-pip 모드로 가상환경을 생성하고 pip를 부트스트랩합니다..."
            python3 -m venv --without-pip "${VENV_DIR}"
            local get_pip
            get_pip="$(mktemp /tmp/get-pip.XXXXXX.py)"
            download_file "https://bootstrap.pypa.io/get-pip.py" "${get_pip}"
            "${VENV_DIR}/bin/python" "${get_pip}" >/dev/null
            rm -f "${get_pip}"
        fi
    fi

    "${VENV_DIR}/bin/python" -m pip install --upgrade pip >/dev/null
    "${VENV_DIR}/bin/pip" install -e "${SCRIPT_DIR}[dev]"
    ok "TabDroid Python 패키지 설치 완료"
}

install_launcher_and_desktop() {
    info "실행 명령어 및 데스크톱 앱 메뉴 아이콘을 등록합니다..."
    mkdir -p "${LOCAL_BIN_DIR}" "${APPS_DIR}" "${ICONS_DIR}"

    cat > "${LOCAL_BIN_DIR}/tabdroid" <<EOF
#!/usr/bin/env bash
export PATH="${LOCAL_BIN_DIR}:${HOME}/Android/Sdk/platform-tools:${PLATFORM_TOOLS_DIR}:\$PATH"
exec "${VENV_DIR}/bin/tabdroid" "\$@"
EOF
    chmod +x "${LOCAL_BIN_DIR}/tabdroid"

    cp "${ASSETS_DIR}/tabdroid.svg" "${ICONS_DIR}/tabdroid.svg"

    sed \
        -e "s|@EXEC_PATH@|${LOCAL_BIN_DIR}/tabdroid|g" \
        -e "s|@ICON_PATH@|${ICONS_DIR}/tabdroid.svg|g" \
        "${ASSETS_DIR}/tabdroid.desktop.in" > "${APPS_DIR}/tabdroid.desktop"

    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "${APPS_DIR}" >/dev/null 2>&1 || true
    fi
    ok "런처 및 데스크톱 아이콘 등록 완료"
}

main() {
    echo "===================================================="
    echo "  TabDroid 설치 마법사"
    echo "===================================================="
    check_system_packages
    ensure_adb
    ensure_scrcpy_server
    setup_venv_and_app
    install_launcher_and_desktop
    echo ""
    echo "===================================================="
    ok "TabDroid 설치가 완료되었습니다!"
    echo ""
    echo "▶ 실행 방법:"
    echo "  1) 앱 메뉴에서 'TabDroid' 검색 후 실행"
    echo "  2) 또는 터미널에서 실행: ${LOCAL_BIN_DIR}/tabdroid"
    echo "     (PATH에 ~/.local/bin 이 포함된 경우: tabdroid)"
    echo ""
    echo "▶ 안드로이드 기기 준비 방법:"
    echo "  - USB 연결: 설정 > 휴대전화 정보 > 빌드 번호 7회 탭 >"
    echo "              개발자 옵션 > 'USB 디버깅' 켜기"
    echo "  - Wi-Fi 연결: 개발자 옵션 > '무선 디버깅' 켜기 후"
    echo "                TabDroid 상단의 'Wi-Fi 페어링' 클릭"
    echo "===================================================="
}

main "$@"
