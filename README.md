# TabDroid

**TabDroid**는 USB 또는 동일한 Wi-Fi(Android 11+ 무선 디버깅)로 연결된 여러 대의 안드로이드 기기를 리눅스(X11 · Wayland) 단일 데스크톱 애플리케이션에서 **멀티탭**으로 보고 제어할 수 있는 프로그램입니다.

---

## 주요 기능

- **멀티탭 동시 제어**: 하나의 창에서 여러 탭을 열어 각 탭마다 서로 다른 안드로이드 기기(USB / Wi-Fi 혼합 가능)를 독립적으로 연결하고 전환할 수 있습니다. (`Ctrl+T` 새 탭, `Ctrl+W` 탭 닫기, `Ctrl+Tab` 탭 전환)
- **기기 이름 기반 선택**: 복잡한 시리얼 번호 대신 기기에 설정된 사용자 이름(예: `Surface Duo 2`, `내 Galaxy S24`)과 `[USB]` / `[Wi-Fi]` 연결 방식을 표시하여 직관적으로 선택할 수 있습니다.
- **Android 11+ Wi-Fi 무선 디버깅 지원**: mDNS 자동 탐색으로 페어링 대기 기기 및 이미 페어링된 기기를 자동으로 찾아주며, 6자리 페어링 코드 입력 또는 `IP:포트` 직접 연결을 지원합니다.
- **연결 중 기기 화면 보호 및 자동 잠금 방지**:
  - 연결 중 기기의 물리 화면을 끄거나(`화면 끄기`, 미지원 기기·고정 해상도·DeX 모드에서는 `최소 밝기` 자동 적용) 어둡게 유지합니다.
  - `scrcpy-server`의 `keep_active=true` + `stay_awake=true`를 통해 15초 자동 잠금 등 기업 보안 정책 환경에서도 연결 중 화면이 잠기지 않도록 유지합니다.
  - 연결 해제, 탭 닫기, 앱 종료 시 기기의 화면 켜짐 상태·밝기·자동 밝기 모드·보조 디스플레이 설정을 연결 전 원래 상태로 복구하며, 포트 포워딩과 원격 세션을 깔끔하게 정리합니다.
- **삼성 휴대폰 정품 Samsung DeX 자동 연동**:
  - 삼성 기기(DeX 지원 모델)를 자동 감지하여 보조 디스플레이 시뮬레이션(`overlay_display_devices`) 및 동적 `display-id` 탐색을 통해 HDMI 어댑터 없이 정품 Samsung DeX 화면을 바로 띄웁니다.
  - 이미 사용자가 수동으로 보조 디스플레이를 켜 둔 경우 그대로 재사용하며, 탭 상단에서 `Samsung DeX ↔ 일반 화면`을 언제든 전환할 수 있습니다.
- **화면 해상도 프리셋 선택**:
  - `기본 (기기 원본)`
  - `가로 HD (1280×720)` / `가로 FHD (1920×1080)`
  - `세로 HD (720×1280)` / `세로 FHD (1080×1920)`
  - 연결 전 또는 연결 중 상단 툴바에서 즉시 변경할 수 있습니다.
- **리눅스 한/영 IME 입력 & 클립보드 동기화**:
  - 리눅스 입력기(IBus, Fcitx5 등)의 한/영 전환 상태를 그대로 사용하여 한글과 영문을 자연스럽게 입력할 수 있습니다.
  - PC ↔ 안드로이드 간 클립보드 양방향 동기화를 지원합니다.
- **드래그 앤 드롭 파일 전송**:
  - 리눅스 파일 관리자에서 기기 화면 위로 파일을 끌어다 놓으면 기기의 내장 공유 저장공간 Download 폴더(`/storage/emulated/0/Download/`)로 전송됩니다.

---

## 요구 사항

- **OS**: Linux (Ubuntu/Debian 등, X11 및 Wayland 지원)
- **Python**: Python 3.10 이상
- **네트워크/도구**: `curl` 또는 `wget` (설치 시 ADB 및 `scrcpy-server` 다운로드용)
- **Android 기기**:
  - USB 연결 시: Android 5.0 이상 (USB 디버깅 활성화)
  - Wi-Fi 무선 디버깅 연결 시: Android 11 이상 (PC와 동일한 Wi-Fi 네트워크)

---

## 설치 방법 (`install.sh`)

초보자도 터미널에서 `./install.sh`만 실행하면 필요한 모든 구성 요소가 자동으로 설치됩니다.

```bash
git clone https://github.com/qua1121/tabdroid.git
cd tabdroid
chmod +x install.sh
./install.sh
```

### `install.sh`가 자동으로 수행하는 작업
1. 시스템 Python 환경 및 필수 런타임 확인 (Ubuntu/Debian에서 `sudo` 사용 시 `android-sdk-platform-tools-common` 등 안내/설치)
2. **ADB(Android Debug Bridge)** 확인 및 미설치 시 Google 공식 Platform Tools 자동 설치
3. **`scrcpy-server` (v5.0.1)** 다운로드 및 SHA-256 체크섬 무결성 검증
4. 프로젝트 내부 독립 가상환경(`.venv`) 생성 및 Python 의존성(`PySide6`, `av`, `zeroconf`) 설치
5. 실행 명령어(`~/.local/bin/tabdroid`) 및 데스크톱 앱 메뉴 아이콘(`tabdroid.desktop`) 등록

---

## 실행 방법

1. 데스크톱 앱 메뉴에서 **TabDroid**를 검색해 실행합니다.
2. 또는 터미널에서 실행합니다:
   ```bash
   tabdroid
   ```
   > 만약 `tabdroid: command not found`가 표시되면 `~/.local/bin/tabdroid`로 실행하거나 `~/.bashrc`에 `export PATH="$HOME/.local/bin:$PATH"`를 추가한 뒤 `source ~/.bashrc`를 실행하세요.

---

## 안드로이드 기기 연결 준비

### 1) USB로 연결하기
1. 안드로이드 기기에서 **설정 → 휴대전화 정보 → 소프트웨어 정보 → 빌드 번호**를 7회 연속 탭하여 **개발자 옵션**을 활성화합니다.
2. **설정 → 개발자 옵션 → USB 디버깅**을 켭니다.
3. USB 케이블로 PC와 연결한 뒤, 기기 화면에 뜨는 **"USB 디버깅을 허용하시겠습니까?"** 팝업에서 **허용**을 누릅니다.
4. TabDroid 탭 목록에서 기기 이름을 선택하고 **선택한 기기 연결**을 클릭합니다.

### 2) 동일한 Wi-Fi로 연결하기 (Android 11+)
1. PC와 안드로이드 기기를 **같은 Wi-Fi**에 연결합니다.
2. 기기의 **설정 → 개발자 옵션 → 무선 디버깅**을 켭니다.
3. **최초 1회 페어링**:
   - 기기에서 **무선 디버깅 → 페어링 코드로 기기 페어링**을 누릅니다.
   - TabDroid 상단 툴바의 **Wi-Fi 페어링** 버튼을 누르고, 자동 탐색된 기기를 선택한 뒤 화면의 **6자리 페어링 코드**를 입력해 **페어링 및 연결**을 클릭합니다.
4. 이후에는 기기에서 무선 디버깅만 켜 두면 TabDroid 기기 목록에 `[Wi-Fi]`로 자동 표시됩니다.

---

## 제거 방법

```bash
./uninstall.sh
```
등록된 실행 명령어, 데스크톱 아이콘, 캐시 파일 및 `.venv` 가상환경이 제거됩니다. (소스 코드 디렉터리는 유지됩니다.)

---

## 문제 해결

- **USB 기기 인식 시 `no permissions` / `unauthorized`가 표시되는 경우**
  - 기기 화면의 USB 디버깅 허용 팝업을 승인했는지 확인하세요.
  - 리눅스 udev 규칙이 누락된 경우 아래 명령을 실행한 뒤 USB 케이블을 다시 연결하세요:
    ```bash
    sudo apt install android-sdk-platform-tools-common
    ```
- **한글 입력이 일부 보안 입력창에서 동작하지 않는 경우**
  - 리눅스 IME 조합 한글은 UTF-8 클립보드 붙여넣기 프로토콜을 통해 전달되므로, 보안상 붙여넣기를 차단하는 앱(금융 앱 비밀번호 등)에서는 입력이 제한될 수 있습니다.

---

## 라이선스 및 오픈소스 안내

- 이 프로젝트는 **GNU General Public License v3.0 (GPL-3.0)** 라이선스를 따릅니다. 자세한 내용은 [LICENSE](LICENSE) 파일을 참고하세요.
- TabDroid는 화면 미러링 및 제어 엔진으로 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy) (`scrcpy-server v5.0.1`)를 사용하며, 설치 시 공식 GitHub 릴리스에서 바이너리를 내려받아 SHA-256 검증 후 사용합니다.
