from __future__ import annotations

import random
import re
import time
from typing import Callable

try:
    import pyautogui  # type: ignore
except Exception:  # pragma: no cover
    pyautogui = None  # type: ignore

try:
    import pyperclip  # type: ignore
except Exception:  # pragma: no cover
    pyperclip = None  # type: ignore
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver import ActionChains
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager


class LoginError(Exception):
    pass


class EditorOpenError(Exception):
    pass


class PostingError(Exception):
    pass


Callback = Callable[[str, str, str], None]  # (step, status, message)


class NaverPoster:
    def __init__(
        self,
        naver_id: str,
        naver_pw: str,
        publish_type: str = "temp",
        type_delay: float = 0.03,
        headless: bool = False,
    ):
        self.naver_id = naver_id
        self.naver_pw = naver_pw
        self.publish_type = publish_type
        self.type_delay = type_delay
        self.headless = headless
        self.driver: webdriver.Chrome | None = None

    def start_driver(self) -> webdriver.Chrome:
        opts = Options()
        opts.add_argument("--window-size=1280,900")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        if self.headless:
            opts.add_argument("--headless=new")

        opts.add_experimental_option("excludeSwitches", ["enable-automation"])
        opts.add_experimental_option("useAutomationExtension", False)

        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=opts)
        self.driver = driver

        # navigator.webdriver 제거 (봇 감지 우회)
        try:
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                {
                    "source": """
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    """,
                },
            )
        except Exception:
            pass

        return driver

    def login(self) -> bool:
        if not self.driver:
            raise LoginError("드라이버가 시작되지 않았습니다.")
        d = self.driver
        d.get("https://nid.naver.com/nidlogin.login?mode=form")
        self._random_sleep(1.0, 2.0)

        try:
            id_el = self._safe_find("#id", timeout=15)
            pw_el = self._safe_find("#pw", timeout=15)
            if not id_el or not pw_el:
                raise LoginError("로그인 입력창(#id/#pw)을 찾지 못했습니다.")

            self._paste_text(id_el, self.naver_id)
            self._paste_text(pw_el, self.naver_pw)

            btn = self._safe_find("#log\\.login", timeout=10)
            if not btn:
                raise LoginError("로그인 버튼(#log.login)을 찾지 못했습니다.")
            btn.click()
            self._random_sleep(1.5, 2.5)

            # 로그인 오류 메시지 감지 (빈 ID/PW, 잘못된 계정 등)
            try:
                from selenium.webdriver.common.by import By as _By
                err_el = d.find_element(_By.CSS_SELECTOR, ".error_message, #err_common, .error, [class*='error']")
                if err_el and err_el.is_displayed() and err_el.text.strip():
                    raise LoginError(f"로그인 오류: {err_el.text.strip()}")
            except LoginError:
                raise
            except Exception:
                pass

            # 성공 판정: nid.naver.com 영역을 벗어났는지
            if "nid.naver.com" in (d.current_url or ""):
                raise LoginError("로그인 실패(캡차/추가인증 가능). 직접 로그인 후 다시 시도해보세요.")
            return True
        except Exception as e:
            raise LoginError(str(e)) from e

    def open_editor(self) -> bool:
        if not self.driver:
            raise EditorOpenError("드라이버가 시작되지 않았습니다.")
        d = self.driver

        d.get(f"https://blog.naver.com/{self.naver_id}/postwrite")
        time.sleep(4)

        # iframe 진입 시도
        switched = False
        for sel in ["iframe#mainFrame", "iframe[name='mainFrame']", "#mainFrame"]:
            try:
                el = self._safe_find(sel, timeout=5)
                if el:
                    d.switch_to.frame(el)
                    switched = True
                    break
            except Exception:
                continue
        if not switched:
            # 최신 에디터는 종종 iframe 없이 열리기도 해서, 실패해도 계속 진행
            pass

        time.sleep(1.5)
        for close_sel in [".se-help-panel-close-btn", ".help_close", "[aria-label='닫기']", ".se_popup_close"]:
            try:
                self._safe_click(close_sel)
            except Exception:
                pass

        return True

    def input_title(self, title: str) -> bool:
        if not self.driver:
            raise PostingError("드라이버가 시작되지 않았습니다.")
        d = self.driver

        selectors = [".se-title-text", "[placeholder='제목을 입력하세요.']", ".se2_inputarea"]
        el = None
        for sel in selectors:
            el = self._safe_find(sel, timeout=5)
            if el:
                break
        if not el:
            raise PostingError("제목 입력창을 찾지 못했습니다. 셀렉터 업데이트가 필요할 수 있습니다.")

        try:
            el.click()
            ActionChains(d).key_down(Keys.COMMAND if _is_mac() else Keys.CONTROL).send_keys("a").key_up(
                Keys.COMMAND if _is_mac() else Keys.CONTROL
            ).perform()
            self._type_human(el, title)
            time.sleep(0.5)
            return True
        except Exception as e:
            raise PostingError(f"제목 입력 실패: {e}") from e

    def input_content(self, content: str) -> bool:
        if not self.driver:
            raise PostingError("드라이버가 시작되지 않았습니다.")
        d = self.driver

        plain = self._md_to_plain(content)

        selectors = [
            ".se-text-paragraph [contenteditable=true]",
            ".se-component-content [contenteditable=true]",
            "#SE_body [contenteditable=true]",
        ]
        candidates = []
        for sel in selectors:
            try:
                els = d.find_elements(By.CSS_SELECTOR, sel)
                candidates.extend(els)
            except Exception:
                continue

        target = None
        for el in candidates:
            try:
                y = el.location.get("y", 0)
                if y >= 200:
                    target = el
                    break
            except Exception:
                continue
        if not target and candidates:
            target = candidates[0]
        if not target:
            raise PostingError("본문 입력 영역을 찾지 못했습니다.")

        try:
            target.click()
            chunks = [plain[i : i + 200] for i in range(0, len(plain), 200)]
            for chunk in chunks:
                for line in chunk.split("\n"):
                    if line:
                        self._type_human(target, line)
                    ActionChains(d).send_keys(Keys.ENTER).perform()
                time.sleep(0.3)
            return True
        except Exception as e:
            raise PostingError(f"본문 입력 실패: {e}") from e

    def save_post(self) -> bool:
        if not self.driver:
            raise PostingError("드라이버가 시작되지 않았습니다.")

        if self.publish_type == "temp":
            btns = [".save_btn", "button[data-type='save']", ".btn_save"]
            clicked = any(self._safe_click(s) for s in btns)
            time.sleep(2)
            return clicked

        btns = [".publish_btn", "button[data-type='publish']", ".btn_publish"]
        clicked = any(self._safe_click(s) for s in btns)
        time.sleep(1.5)
        for ok in [".btn_ok", ".se-publish-btn", ".confirm_btn"]:
            if self._safe_click(ok):
                break
        time.sleep(2)
        return clicked

    def post_one(self, title: str, content: str, callback: Callback | None = None) -> bool:
        if not self.driver:
            raise PostingError("드라이버가 시작되지 않았습니다.")
        d = self.driver

        def cb(step: str, status: str, msg: str) -> None:
            if callback:
                callback(step, status, msg)

        try:
            cb("open_editor", "START", "에디터 열기")
            self.open_editor()
            cb("open_editor", "OK", "에디터 준비 완료")

            cb("title", "START", "제목 입력")
            self.input_title(title)
            cb("title", "OK", "제목 입력 완료")

            cb("content", "START", "본문 입력")
            self.input_content(content)
            cb("content", "OK", "본문 입력 완료")

            cb("save", "START", "저장/발행")
            ok = self.save_post()
            cb("save", "OK" if ok else "FAIL", "저장/발행 완료" if ok else "저장/발행 실패")

            try:
                d.switch_to.default_content()
            except Exception:
                pass
            return ok
        except Exception as e:
            try:
                d.switch_to.default_content()
            except Exception:
                pass
            raise PostingError(str(e)) from e

    def post_batch(self, posts: list[dict[str, str]], delay_sec: int = 30, callback=None) -> dict:
        success = 0
        failed = 0
        errors: list[str] = []

        for idx, p in enumerate(posts):
            title = p.get("title", "")
            content = p.get("content", "")
            try:
                if callback:
                    callback(idx + 1, len(posts), title, "START")
                self.post_one(title, content)
                success += 1
                if callback:
                    callback(idx + 1, len(posts), title, "OK")
            except Exception as e:
                failed += 1
                errors.append(f"{title}: {e}")
                if callback:
                    callback(idx + 1, len(posts), title, "FAIL")

            if idx < len(posts) - 1:
                for _ in range(delay_sec):
                    time.sleep(1)

        return {"success": success, "failed": failed, "errors": errors}

    def close(self) -> None:
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None

    def __enter__(self) -> "NaverPoster":
        self.start_driver()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _paste_text(self, element, text: str) -> None:
        # 1) JS value setter — React/Vue 폼에 가장 잘 먹음
        try:
            self.driver.execute_script(
                """
                var el = arguments[0], val = arguments[1];
                el.focus();
                var proto = Object.getPrototypeOf(el);
                var desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) desc.set.call(el, val);
                else el.value = val;
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
                try {
                  el.dispatchEvent(new InputEvent('input', {bubbles: true, inputType: 'insertFromPaste', data: val}));
                } catch(e) {}
                """,
                element,
                text,
            )
            time.sleep(0.3)
            val = self.driver.execute_script("return arguments[0].value;", element)
            if val == text:
                return
        except Exception:
            pass

        # 2) pyperclip + pyautogui (사용 가능할 때만)
        if pyperclip is not None and pyautogui is not None:
            element.click()
            time.sleep(random.uniform(0.2, 0.4))
            pyperclip.copy(text)
            time.sleep(0.2)
            pyautogui.hotkey("command" if _is_mac() else "ctrl", "v")
            time.sleep(random.uniform(0.3, 0.6))
            try:
                val = self.driver.execute_script("return arguments[0].value;", element)
                if val == text:
                    return
            except Exception:
                pass

        # 3) ActionChains 한 글자씩 — 최후 수단
        element.click()
        time.sleep(0.2)
        mod = Keys.COMMAND if _is_mac() else Keys.CONTROL
        ActionChains(self.driver).key_down(mod).send_keys("a").key_up(mod).perform()
        self._type_human(element, text)

    def _type_human(self, element, text: str) -> None:
        # element는 이미 focus돼 있다고 가정
        d = self.driver
        if not d:
            return
        chunks = [text[i : i + 200] for i in range(0, len(text), 200)]
        for ch in chunks:
            actions = ActionChains(d)
            for c in ch:
                actions.send_keys(c)
                actions.pause(self.type_delay)
            actions.perform()

    def _safe_find(self, selector: str, timeout: int = 10):
        if not self.driver:
            return None
        d = self.driver
        try:
            wait = WebDriverWait(d, timeout)
            return wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, selector)))
        except TimeoutException:
            return None
        except Exception:
            return None

    def _safe_click(self, selector: str) -> bool:
        el = self._safe_find(selector, timeout=5)
        if not el:
            return False
        try:
            el.click()
            return True
        except Exception:
            return False

    def _random_sleep(self, min_s: float = 0.5, max_s: float = 1.5) -> None:
        time.sleep(random.uniform(min_s, max_s))

    def _md_to_plain(self, markdown_text: str) -> str:
        s = markdown_text or ""
        s = re.sub(r"^#{1,6}\s*", "", s, flags=re.M)
        s = s.replace("**", "")
        s = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", s)  # 이미지 제거
        s = re.sub(r"\n{3,}", "\n\n", s)
        return s.strip()


def _is_mac() -> bool:
    import sys

    return sys.platform == "darwin"

