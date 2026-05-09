# Autoblog

네이버 블로그용 **글 초안 생성·스타일 반영·(선택) 엑셀 일괄 처리**를 돕는 로컬 웹 앱입니다.  
백엔드는 **FastAPI**, 프론트는 **React(Vite)** 이며, 상품 페이지 분석에는 **Playwright** 를 사용합니다.

저장소: [https://github.com/gyu-bin/Autoblog](https://github.com/gyu-bin/Autoblog)

---

## 목차

1. [필수 환경](#필수-환경)
2. [저장소 클론](#저장소-클론)
3. [백엔드 설정·실행](#백엔드-설정실행)
4. [프론트엔드 설정·실행](#프론트엔드-설정실행)
5. [환경 변수 (.env)](#환경-변수-env)
6. [웹 화면 사용법](#웹-화면-사용법)
7. [네이버 스마트스토어 상품 링크](#네이버-스마트스토어-상품-링크)
8. [CLI(선택)](#cli선택)
9. [주의사항](#주의사항)
10. [문제 해결](#문제-해결)

---

## 필수 환경

- **Python 3.10+** (프로젝트에 맞는 버전 권장)
- **Node.js 20+** 및 **npm**
- **macOS / Windows / Linux** (상품 캡처는 **Google Chrome 또는 Microsoft Edge** 설치 권장)
- **AI API 키** 중 하나 이상: OpenAI, Google Gemini, Anthropic Claude  
  (상품 글 생성 시 OpenAI + 비전 모델 조합을 쓰는 경우가 많음)

---

## 저장소 클론

```bash
git clone https://github.com/gyu-bin/Autoblog.git
cd Autoblog
```

실제 코드는 저장소 루트 아래 **`naver_blog_auto/`** 폴더에 있습니다.

---

## 백엔드 설정·실행

터미널에서 프로젝트의 **`naver_blog_auto`** 디렉터리로 이동합니다.

```bash
cd naver_blog_auto
```

### 1) 환경 변수 파일

```bash
cp .env.example .env
```

`.env` 를 열어 API 키·네이버 계정 등을 입력합니다. (자세한 항목은 [환경 변수](#환경-변수-env))

### 2) 백엔드 실행 스크립트

```bash
chmod +x web_api/run_dev.sh
./web_api/run_dev.sh
```

- 전용 가상환경 `web_api/.venv` 가 없으면 생성하고, `web_api/requirements.txt` 를 설치합니다.
- 최초 1회 **Playwright Chromium** 설치가 진행될 수 있습니다.
- 기본 주소: **`http://127.0.0.1:8000`**  
  (Uvicorn `--reload --port 8000`)

백엔드를 중지하려면 해당 터미널에서 `Ctrl+C` 입니다.

---

## 프론트엔드 설정·실행

**새 터미널**에서:

```bash
cd naver_blog_auto/web
cp .env.example .env
npm install
npm run dev
```

- 브라우저에서 Vite가 안내하는 주소로 접속합니다. (보통 **`http://localhost:5173`**)
- `.env` 의 `VITE_API_BASE` 가 백엔드와 맞아야 합니다. 로컬 기본값은 다음과 같습니다.

```env
VITE_API_BASE=http://localhost:8000
```

프론트 화면 하단 등에 표시되는 **API 주소**가 백엔드와 일치하는지 확인하세요.

---

## 환경 변수 (.env)

### `naver_blog_auto/.env` (백엔드·CLI 공통)

| 변수 | 설명 |
|------|------|
| `NAVER_ID` | 네이버 아이디 (블로그 자동 포스팅 등 기존 기능용, 상품 캡처 자동 로그인에는 사용하지 않음) |
| `NAVER_PW` | 네이버 비밀번호 |
| `OPENAI_API_KEY` | OpenAI API 키 |
| `GEMINI_API_KEY` | Google Gemini API 키 |
| `CLAUDE_API_KEY` | Anthropic Claude API 키 |

실제 키는 **절대 Git에 커밋하지 마세요.** `.env` 는 `.gitignore` 로 제외되어 있습니다.

### `naver_blog_auto/web/.env` (프론트)

| 변수 | 설명 |
|------|------|
| `VITE_API_BASE` | FastAPI 서버 URL (예: `http://localhost:8000`) |

---

## 웹 화면 사용법

1. **백엔드**와 **프론트**를 각각 실행한 뒤 브라우저에서 웹 앱을 엽니다.
2. **설정**에서 AI 제공자(OpenAI / Gemini / Claude)·모델·API 키·네이버 계정 등을 입력하고 저장합니다.
3. **블로그 스타일 분석**  
   - 본인 블로그 RSS 또는 샘플 텍스트로 스타일을 분석하면, 이후 생성 글의 **시스템 프롬프트**에 어조·문체·이모지 등이 반영됩니다.
4. **상품 링크** 탭  
   - 네이버 스마트스토어 등 상품 URL로 **구매 유도형 초안**을 만듭니다. (아래 절 참고)
5. **초안 변환**  
   - 생성된 마크다운을 네이버 에디터에 맞게 변환하거나 이미지를 붙일 수 있습니다.
6. 상품 탭에서 **「초안으로 가져오기」** 시, **텍스트만** 변환 탭으로 넘어가고 **캡처 스크린샷은 붙이지 않도록** 되어 있습니다.

---

## 네이버 스마트스토어 상품 링크

네이버는 자동화 브라우저를 봇으로 판단할 수 있어, **보안 확인 → 로그인 → 2단계 인증**이 뜰 수 있습니다.

이 프로젝트는 **`naver_blog_auto/web_api/.chrome_profile_naver/`** 에 **전용 Chrome 프로필**을 두어, **처음 한 번만** 브라우저 창에서 직접 인증을 통과하면 이후에는 같은 프로필로 재접속합니다.

### 권장 옵션

- **상세 이미지까지 (Playwright)** 켜기  
- **성공률 우선 모드** 켜기 (headful: 실제 창이 뜸 → 인증을 직접 처리 가능)

### 첫 실행 시

1. 「글 생성」을 누르면 Chrome(또는 Edge) 창이 열립니다.
2. 화면에서 **보안 확인·로그인·2단계 인증**을 직접 완료합니다. (서버는 최대 약 5분 대기)
3. 통과 후 자동으로 상품 페이지 캡처·요약이 진행됩니다.

### 인증을 처음부터 다시 받고 싶을 때

웹 UI의 **「네이버 인증 초기화」** 버튼을 누르거나, API로 다음을 호출합니다.

```http
POST /store/naver/reset_profile
```

### 쿠팡 등 타 쇼핑몰

Akamai 등 봇 차단으로 **자동 접속이 막히는 경우가 많습니다.** 현재 웹 안내는 **네이버 스마트스토어 중심**으로 두는 것을 권장합니다.

---

## CLI(선택)

`naver_blog_auto` 폴더에서 가상환경을 켠 뒤 `main.py` 등을 실행하는 방식의 CLI도 있습니다.  
웹과 동일하게 `.env` 와 `settings.json` 설정이 필요할 수 있습니다.

```bash
cd naver_blog_auto
source .venv/bin/activate   # Windows는 Scripts\activate
python main.py --help       # 실제 옵션은 main.py 참고
```

(일상 사용은 **웹 + `run_dev.sh`** 가 가장 단순합니다.)

---

## 주의사항

- **저작권·이용약관**: 상품 페이지·리뷰·이미지의 무단 복제·재배포는 쇼핑몰·판매자 약관을 따르세요.
- **자동 포스팅**: 네이버 정책·로그인 보안을 준수하고, 과도한 자동화는 제재 대상이 될 수 있습니다.
- **API 비용**: OpenAI/Gemini/Claude 호출마다 과금될 수 있습니다.
- **개인정보**: `.env`, `web_api/.chrome_profile_naver/`, `web_api/uploads/` 등은 저장소에 올리지 마세요.

---

## 문제 해결

| 증상 | 확인 사항 |
|------|-----------|
| 프론트에서 API 오류 | `VITE_API_BASE` 와 백엔드 포트(8000) 일치, CORS는 백엔드에서 허용됨 |
| Playwright 오류 | `./web_api/run_dev.sh` 로 venv 설치 후 `playwright install chromium` (필요 시 `playwright install chrome`) |
| 네이버 인증이 매번 뜸 | Chrome/Edge 설치 여부, **성공률 우선 모드** 사용, 한 번 통과 후 프로필 유지. 안 되면 **네이버 인증 초기화** 후 다시 1회 인증 |
| 상품 글이 짧거나 빈약함 | Playwright·OCR·리뷰 옵션 켜기, AI `max_tokens` 설정 확인 |

---

## 라이선스

별도 라이선스 파일이 없으면 저장소 소유자의 정책을 따릅니다. 필요 시 `LICENSE` 파일을 추가하세요.
