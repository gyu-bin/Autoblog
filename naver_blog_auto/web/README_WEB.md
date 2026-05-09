# 웹 버전 실행 방법

## 1) 백엔드(FastAPI)

FastAPI는 selenium 환경과 의존성이 충돌할 수 있어서, 백엔드는 **전용 venv**로 실행합니다.

프로젝트 루트(`naver_blog_auto/`)에서:

```bash
chmod +x web_api/run_dev.sh
./web_api/run_dev.sh
```

## 2) 프론트(React + Vite)

다른 터미널에서:

```bash
cd web
npm install
npm run dev
```

Vite가 출력하는 주소(보통 `http://localhost:5173`)로 접속하면 됩니다.

