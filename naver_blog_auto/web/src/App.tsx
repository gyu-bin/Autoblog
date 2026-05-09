import { useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import './App.css'

const BLOG_STYLE_LS = 'naver_blog_auto_web_blog_style'

type BlogStyle = {
  tone?: string
  style?: string
  paragraph?: string
  emoji?: string
  vocabulary?: string
  greeting?: string
  closing?: string
  characteristics?: string[]
  summary?: string
}

function normalizeBlogStyle(raw: unknown): BlogStyle | null {
  if (!raw || typeof raw !== 'object') return null
  const o = raw as Record<string, unknown>
  const textKeys = ['tone', 'style', 'paragraph', 'emoji', 'vocabulary', 'greeting', 'closing', 'summary'] as const
  const hasText = textKeys.some((k) => String(o[k] ?? '').trim().length > 0)
  const ch = o.characteristics
  const hasChars =
    Array.isArray(ch) && ch.some((c) => typeof c === 'string' && (c as string).trim().length > 0)
  if (!hasText && !hasChars) return null
  return {
    tone: typeof o.tone === 'string' ? o.tone : undefined,
    style: typeof o.style === 'string' ? o.style : undefined,
    paragraph: typeof o.paragraph === 'string' ? o.paragraph : undefined,
    emoji: typeof o.emoji === 'string' ? o.emoji : undefined,
    vocabulary: typeof o.vocabulary === 'string' ? o.vocabulary : undefined,
    greeting: typeof o.greeting === 'string' ? o.greeting : undefined,
    closing: typeof o.closing === 'string' ? o.closing : undefined,
    summary: typeof o.summary === 'string' ? o.summary : undefined,
    characteristics: Array.isArray(ch)
      ? ch.filter((c): c is string => typeof c === 'string' && c.trim().length > 0)
      : undefined,
  }
}

function loadBlogStyleFromLS(): BlogStyle | null {
  try {
    const t = localStorage.getItem(BLOG_STYLE_LS)
    if (!t) return null
    return normalizeBlogStyle(JSON.parse(t))
  } catch {
    return null
  }
}

function saveBlogStyleToLS(s: BlogStyle | null) {
  try {
    if (!s) localStorage.removeItem(BLOG_STYLE_LS)
    else localStorage.setItem(BLOG_STYLE_LS, JSON.stringify(s))
  } catch {
    /* ignore */
  }
}

function App() {
  const apiBase = useMemo(() => import.meta.env.VITE_API_BASE || 'http://localhost:8000', [])

  const [tab, setTab] = useState<'settings' | 'batch' | 'store' | 'convert' | 'logs'>('settings')
  const [status, setStatus] = useState<string>('대기 중')

  const [provider, setProvider] = useState<'gemini' | 'claude' | 'openai'>('gemini')
  const [apiKey, setApiKey] = useState<string>('')
  const [customPrompt, setCustomPrompt] = useState<string>('')
  const [naverId, setNaverId] = useState<string>('')
  const [naverPw, setNaverPw] = useState<string>('')
  const [publishType, setPublishType] = useState<'temp' | 'now'>('temp')
  const [postDelay, setPostDelay] = useState<number>(30)
  const [typeDelay, setTypeDelay] = useState<number>(0.03)

  const [blogId, setBlogId] = useState<string>('')
  const [styleText, setStyleText] = useState<string>('')
  const [blogStyle, setBlogStyle] = useState<BlogStyle | null>(null)
  const [rssPosts, setRssPosts] = useState<Array<{ title: string; content: string }>>([])

  const [excelPath, setExcelPath] = useState<string>('')
  const [rows, setRows] = useState<Array<any>>([])
  const [stats, setStats] = useState<any>(null)
  const [logs, setLogs] = useState<string[]>([])

  const [aiTestOk, setAiTestOk] = useState<boolean | null>(null)
  const [aiTestMsg, setAiTestMsg] = useState<string>('')

  const [draftTitle, setDraftTitle] = useState<string>('')
  const [draftText, setDraftText] = useState<string>('')
  const [draftMedia, setDraftMedia] = useState<File[]>([])
  const [draftMediaPreviews, setDraftMediaPreviews] = useState<
    Array<{ id: string; file: File; url: string; kind: 'image' | 'video' | 'other' }>
  >([])
  const [draftServerMediaPaths, setDraftServerMediaPaths] = useState<string[]>([])
  const [converted, setConverted] = useState<string>('')
  const [convertedImages, setConvertedImages] = useState<string[]>([])
  const [isConverting, setIsConverting] = useState<boolean>(false)
  const [isTestingAI, setIsTestingAI] = useState<boolean>(false)

  const storeAbortRef = useRef<AbortController | null>(null)
  const convertAbortRef = useRef<AbortController | null>(null)

  const [storeUrl, setStoreUrl] = useState<string>('')
  const [isStoreLoading, setIsStoreLoading] = useState<boolean>(false)
  const [storeMd, setStoreMd] = useState<string>('')
  const [storeMeta, setStoreMeta] = useState<any>(null)
  const [storeUseVisual, setStoreUseVisual] = useState<boolean>(true)
  const [storeUseOcr, setStoreUseOcr] = useState<boolean>(false)
  const [storeIncludeReviews, setStoreIncludeReviews] = useState<boolean>(true)
  const [storeSuccessMode, setStoreSuccessMode] = useState<boolean>(true)
  const [storeShots, setStoreShots] = useState<string[]>([])

  // === 두 상품 비교 모드 ===
  const [storeCompareMode, setStoreCompareMode] = useState<boolean>(false)
  const [storeUrlB, setStoreUrlB] = useState<string>('')
  const [storeCompareItems, setStoreCompareItems] = useState<
    Array<{ label: string; url: string; meta: any; screenshots: string[] }>
  >([])

  const [viewerOpen, setViewerOpen] = useState<boolean>(false)
  const [viewerItems, setViewerItems] = useState<string[]>([])
  const [viewerIndex, setViewerIndex] = useState<number>(0)

  async function api<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: {
        'Content-Type': init?.body instanceof FormData ? undefined : 'application/json',
        ...(init?.headers || {}),
      } as any,
    })
    if (!res.ok) {
      const txt = await res.text()
      throw new Error(txt || `HTTP ${res.status}`)
    }
    return (await res.json()) as T
  }

  async function loadConfig() {
    try {
      const cfg = await api<any>('/config')
      setProvider(cfg.ai_provider || 'gemini')
      setCustomPrompt(cfg.custom_prompt || '')
      setNaverId(cfg.naver_id || '')
      setNaverPw('') // 보안상 다시 입력
      setPublishType(cfg.publish_type || 'temp')
      setPostDelay(Number(cfg.post_delay_sec ?? 30))
      setTypeDelay(Number(cfg.type_delay_sec ?? 0.03))
      setExcelPath(cfg.excel_path || '')
      const fromLs = loadBlogStyleFromLS()
      const fromServer = normalizeBlogStyle(cfg.blog_style)
      // 브라우저에 분석본이 있으면 우선(스타일 분석은 파일에 저장하지 않으므로 재시작 후에도 웹 기준 유지)
      setBlogStyle(fromLs ?? fromServer)
    } catch (e: any) {
      setStatus(`설정 로드 실패: ${e.message}`)
    }
  }

  function applyAnalyzedStyle(style: unknown) {
    const norm = normalizeBlogStyle(style)
    setBlogStyle(norm)
    saveBlogStyleToLS(norm)
  }

  async function saveConfig() {
    setStatus('설정 저장 중...')
    try {
      const payload: any = {
        ai_provider: provider,
        custom_prompt: customPrompt,
        naver_id: naverId,
        publish_type: publishType,
        post_delay_sec: postDelay,
        type_delay_sec: typeDelay,
        excel_path: excelPath,
      }
      if (naverPw.trim()) payload.naver_pw = naverPw
      if (apiKey.trim()) {
        if (provider === 'gemini') payload.gemini_api_key = apiKey
        if (provider === 'claude') payload.claude_api_key = apiKey
        if (provider === 'openai') payload.openai_api_key = apiKey
      }
      await api('/config', { method: 'POST', body: JSON.stringify(payload) })
      setStatus('설정 저장 완료')
      setApiKey('')
      setNaverPw('')
    } catch (e: any) {
      setStatus(`설정 저장 실패: ${e.message}`)
    }
  }

  async function testAI() {
    setStatus('AI 연결 테스트 중...')
    setIsTestingAI(true)
    try {
      await saveConfig()
      const r = await api<{ ok: boolean; message: string }>('/ai/test', {
        method: 'POST',
        body: JSON.stringify({ provider }),
      })
      setAiTestOk(r.ok)
      setAiTestMsg(r.message)
      setStatus((r.ok ? '✅ ' : '❌ ') + r.message)
    } catch (e: any) {
      setAiTestOk(false)
      setAiTestMsg(e.message)
      setStatus(`테스트 실패: ${e.message}`)
    } finally {
      setIsTestingAI(false)
    }
  }

  async function analyzeByRss() {
    if (!blogId.trim()) return setStatus('블로그 ID를 입력하세요')
    setStatus('RSS 스타일 분석 중...')
    try {
      try {
        const rss = await api<{ ok: boolean; posts: Array<{ title: string; content: string }> }>(
          `/style/rss?blog_id=${encodeURIComponent(blogId)}&max_posts=4`,
        )
        setRssPosts(rss.posts || [])
      } catch {
        setRssPosts([])
      }
      const r = await api<{ ok: boolean; style: any }>('/style/analyze', {
        method: 'POST',
        body: JSON.stringify({ blog_id: blogId, provider }),
      })
      applyAnalyzedStyle(r.style)
      setStatus('스타일 분석 완료 · 상품 링크·초안 변환에 이 스타일이 적용됩니다')
    } catch (e: any) {
      setStatus(`분석 실패: ${e.message}`)
    }
  }

  async function analyzeByText() {
    if (!styleText.trim()) return setStatus('분석할 텍스트를 입력하세요')
    setStatus('텍스트 스타일 분석 중...')
    try {
      const r = await api<{ ok: boolean; style: any }>('/style/analyze', {
        method: 'POST',
        body: JSON.stringify({ text: styleText, provider }),
      })
      applyAnalyzedStyle(r.style)
      setStatus('스타일 분석 완료 · 상품 링크·초안 변환에 이 스타일이 적용됩니다')
    } catch (e: any) {
      setStatus(`분석 실패: ${e.message}`)
    }
  }

  async function uploadExcel(file: File) {
    setStatus('엑셀 업로드 중...')
    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await fetch(`${apiBase}/excel/upload`, { method: 'POST', body: fd })
      if (!res.ok) throw new Error(await res.text())
      const j = await res.json()
      setExcelPath(j.path)
      setStatus('업로드 완료')
      await refreshRows(j.path)
    } catch (e: any) {
      setStatus(`업로드 실패: ${e.message}`)
    }
  }

  async function refreshRows(path?: string) {
    setStatus('엑셀 로드 중...')
    try {
      const q = path || excelPath
      const r = await api<any>(`/excel/rows?path=${encodeURIComponent(q)}`)
      setRows(r.rows || [])
      setStats(r.stats || null)
      setStatus('엑셀 로드 완료')
    } catch (e: any) {
      setStatus(`엑셀 로드 실패: ${e.message}`)
    }
  }

  async function refreshLogs() {
    try {
      const r = await api<any>('/logs?lines=300')
      setLogs(r.lines || [])
    } catch {
      // ignore
    }
  }

  async function cancelStoreGeneration() {
    try {
      await fetch(`${apiBase}/store/cancel`, { method: 'POST' })
    } catch {
      /* ignore */
    }
    storeAbortRef.current?.abort()
  }

  function clearStoreGenerationResult() {
    setStoreMd('')
    setStoreMeta(null)
    setStoreShots([])
    setStoreCompareItems([])
    setStatus('생성 결과를 지웠습니다.')
  }

  async function compareStores() {
    if (!storeUrl.trim() || !storeUrlB.trim()) {
      return setStatus('상품 A, 상품 B 두 개의 링크를 모두 입력하세요')
    }
    if (storeUrl.trim() === storeUrlB.trim()) {
      return setStatus('두 링크가 동일합니다. 서로 다른 상품을 입력하세요')
    }
    storeAbortRef.current?.abort()
    const ac = new AbortController()
    storeAbortRef.current = ac
    setIsStoreLoading(true)
    setStatus('두 상품 캡처 + 비교 글 생성 중... (시간이 좀 걸립니다)')
    try {
      await saveConfig()
      const body: Record<string, unknown> = {
        url_a: storeUrl,
        url_b: storeUrlB,
        provider,
        use_visual: storeUseVisual,
        use_ocr: storeUseOcr,
        include_reviews: storeIncludeReviews,
        success_mode: storeSuccessMode,
      }
      if (blogStyle) body.blog_style = blogStyle

      const res = await fetch(`${apiBase}/store/compare`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: ac.signal,
      })
      if (!res.ok) {
        if (res.status === 409) {
          setStatus('비교 글 생성을 취소했습니다.')
          return
        }
        const txt = await res.text()
        throw new Error(txt || `HTTP ${res.status}`)
      }
      const r = (await res.json()) as any
      setStoreMd(r.content || '')
      setStoreCompareItems(r.items || [])
      // 단일 모드 위젯들 초기화 — 비교 결과만 보이게
      setStoreMeta(null)
      setStoreShots([])
      setStatus('비교 글 생성 완료')
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        setStatus('비교 글 생성을 취소했습니다.')
      } else {
        setStatus(`비교 글 생성 실패: ${e.message}`)
      }
    } finally {
      storeAbortRef.current = null
      setIsStoreLoading(false)
    }
  }

  async function summarizeStore() {
    if (!storeUrl.trim()) return setStatus('상품 링크를 입력하세요')
    storeAbortRef.current?.abort()
    const ac = new AbortController()
    storeAbortRef.current = ac
    setIsStoreLoading(true)
    setStatus('상품 링크 분석 및 글 생성 중...')
    try {
      await saveConfig()
      const storeBody: Record<string, unknown> = {
        url: storeUrl,
        provider,
        use_visual: storeUseVisual,
        use_ocr: storeUseOcr,
        include_reviews: storeIncludeReviews,
        success_mode: storeSuccessMode,
      }
      if (blogStyle) storeBody.blog_style = blogStyle

      const res = await fetch(`${apiBase}/store/summarize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(storeBody),
        signal: ac.signal,
      })
      if (!res.ok) {
        if (res.status === 409) {
          setStatus('상품 글 생성을 취소했습니다.')
          return
        }
        const txt = await res.text()
        throw new Error(txt || `HTTP ${res.status}`)
      }
      const r = (await res.json()) as any
      setStoreMd(r.content || '')
      setStoreMeta(r.meta || null)
      setStoreShots(r.screenshots || [])
      setStatus('상품 글 생성 완료')
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        setStatus('상품 글 생성을 취소했습니다.')
      } else {
        setStatus(`상품 글 생성 실패: ${e.message}`)
      }
    } finally {
      storeAbortRef.current = null
      setIsStoreLoading(false)
    }
  }

  async function cancelDraftConversion() {
    convertAbortRef.current?.abort()
  }

  async function resetNaverProfile() {
    if (
      !confirm(
        '네이버 인증 프로필을 초기화합니다.\n다음 캡처에서 사람인증/로그인/2단계 인증을 처음부터 한 번 더 통과해야 합니다.\n계속할까요?',
      )
    )
      return
    try {
      const res = await fetch(`${apiBase}/store/naver/reset_profile`, { method: 'POST' })
      if (!res.ok) throw new Error(await res.text())
      setStatus('네이버 인증 프로필을 초기화했습니다. 다음 캡처에서 직접 인증해 주세요.')
    } catch (e: any) {
      setStatus(`프로필 초기화 실패: ${e.message}`)
    }
  }

  function startDraftFromStore() {
    let title = (storeMeta?.title || '').trim()
    if (!title && storeCompareItems.length === 2) {
      const ta = (storeCompareItems[0]?.meta?.title || '상품 A').trim()
      const tb = (storeCompareItems[1]?.meta?.title || '상품 B').trim()
      title = `${ta} vs ${tb} 비교`
    }
    if (!title) title = '상품 소개'
    setDraftTitle(title)
    setDraftText(storeMd || '')
    setDraftServerMediaPaths([])
    setStatus('상품 링크 결과를 초안으로 가져왔습니다. (캡처 이미지는 가져오지 않음)')
    setTab('convert')
  }

  function openViewer(items: string[], index: number) {
    setViewerItems(items)
    setViewerIndex(index)
    setViewerOpen(true)
  }

  function closeViewer() {
    setViewerOpen(false)
  }

  function viewerPrev() {
    setViewerIndex((i) => (i - 1 + viewerItems.length) % viewerItems.length)
  }

  function viewerNext() {
    setViewerIndex((i) => (i + 1) % viewerItems.length)
  }

  async function convertDraft() {
    if (!draftTitle.trim()) return setStatus('제목을 입력하세요')
    if (!draftText.trim()) return setStatus('초안을 입력하세요')

    convertAbortRef.current?.abort()
    const ac = new AbortController()
    convertAbortRef.current = ac
    setStatus('초안을 블로그 글로 변환 중...')
    setIsConverting(true)
    try {
      await saveConfig()
      const fd = new FormData()
      fd.append('title', draftTitle)
      fd.append('draft', draftText)
      fd.append('provider', provider)
      if (blogStyle) fd.append('blog_style_json', JSON.stringify(blogStyle))
      for (const f of draftMedia) fd.append('media', f)
      for (const p of draftServerMediaPaths) fd.append('media_paths', p)

      const res = await fetch(`${apiBase}/draft/convert`, { method: 'POST', body: fd, signal: ac.signal })
      if (!res.ok) throw new Error(await res.text())
      const j = await res.json()
      const media = (j.media || []) as Array<{ kind: string; name: string }>
      const imageNames = media.filter((m) => m.kind === 'image').map((m) => m.name)
      setConvertedImages(imageNames)
      let md = (j.content || '') as string
      for (const m of media) {
        const base = m.kind === 'video' ? `${apiBase}/uploads/media/` : `${apiBase}/uploads/images/`
        const name = m.name
        md = md.replaceAll(`](${name})`, `](${base}${name})`)
        md = md.replaceAll(`src="${name}"`, `src="${base}${name}"`)
      }
      setConverted(md)
      setStatus('변환 완료')
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        setStatus('변환을 취소했습니다.')
      } else {
        setStatus(`변환 실패: ${e.message}`)
      }
    } finally {
      convertAbortRef.current = null
      setIsConverting(false)
    }
  }

  function clearDraftConversionResult() {
    setConverted('')
    setConvertedImages([])
    setStatus('변환 결과를 지웠습니다.')
  }

  useEffect(() => {
    // revoke object urls on unmount
    return () => {
      for (const p of draftMediaPreviews) URL.revokeObjectURL(p.url)
    }
  }, [draftMediaPreviews])

  function addDraftMedia(files: File[]) {
    if (files.length === 0) return
    const next = [...draftMediaPreviews]
    for (const f of files) {
      const id = `${f.name}_${f.size}_${f.lastModified}_${Math.random().toString(16).slice(2)}`
      const ct = (f.type || '').toLowerCase()
      const kind: 'image' | 'video' | 'other' = ct.startsWith('image/')
        ? 'image'
        : ct.startsWith('video/')
          ? 'video'
          : 'other'
      next.push({ id, file: f, url: URL.createObjectURL(f), kind })
    }
    setDraftMediaPreviews(next)
    setDraftMedia(next.map((x) => x.file))
  }

  function removeDraftMedia(id: string) {
    const next = draftMediaPreviews.filter((p) => p.id !== id)
    const removed = draftMediaPreviews.find((p) => p.id === id)
    if (removed) URL.revokeObjectURL(removed.url)
    setDraftMediaPreviews(next)
    setDraftMedia(next.map((x) => x.file))
  }

  useEffect(() => {
    loadConfig()
  }, [])

  useEffect(() => {
    // 로그 탭에서만 폴링 (과도한 호출 방지)
    if (tab !== 'logs') return

    refreshLogs()
    const t = window.setInterval(() => {
      if (document.visibilityState === 'visible') refreshLogs()
    }, 5000)
    return () => window.clearInterval(t)
  }, [tab])

  return (
    <div className="page">
      {isConverting && (
        <div className="topNotice">
          <span className="spinner" />
          <span className="topNoticeMsg">변환 중입니다. 잠시만 기다려주세요…</span>
          <span className="topNoticeSpacer" />
          <button type="button" className="noticeCancelBtn" onClick={cancelDraftConversion}>
            취소
          </button>
        </div>
      )}
      {isStoreLoading && (
        <div className="topNotice">
          <span className="spinner" />
          <span className="topNoticeMsg">상품 정보를 불러오고 글을 생성 중입니다…</span>
          <span className="topNoticeSpacer" />
          <button type="button" className="noticeCancelBtn" onClick={cancelStoreGeneration}>
            취소
          </button>
        </div>
      )}
      <header className="header">
        <div className="brand">네이버 블로그 AI 자동화 (Web)</div>
        <div className="meta">API: {apiBase}</div>
      </header>

      {viewerOpen && viewerItems.length > 0 && (
        <div
          className="viewerOverlay"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeViewer()
          }}
        >
          <div className="viewerBody">
            <div className="viewerTop">
              <div className="viewerCount">
                {viewerIndex + 1} / {viewerItems.length}
              </div>
              <button className="viewerClose" onClick={closeViewer} type="button">
                닫기
              </button>
            </div>
            <div className="viewerMain">
              <button className="viewerNav" onClick={viewerPrev} type="button" aria-label="previous">
                ‹
              </button>
              <img className="viewerImg" src={viewerItems[viewerIndex]} alt="preview" />
              <button className="viewerNav" onClick={viewerNext} type="button" aria-label="next">
                ›
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="layout">
        <aside className="sidebar">
          <button className={tab === 'settings' ? 'active' : ''} onClick={() => setTab('settings')}>
            설정
          </button>
          <button className={tab === 'batch' ? 'active' : ''} onClick={() => setTab('batch')}>
            배치실행
          </button>
          <button className={tab === 'store' ? 'active' : ''} onClick={() => setTab('store')}>
            상품 링크
          </button>
          <button className={tab === 'convert' ? 'active' : ''} onClick={() => setTab('convert')}>
            초안→블로그 글
          </button>
          <button className={tab === 'logs' ? 'active' : ''} onClick={() => setTab('logs')}>
            로그
          </button>
        </aside>

        <main className="content">
          {tab === 'settings' && (
            <div className="panel">
              <h2>블로그 스타일 분석</h2>
              <div className="row">
                <input placeholder="네이버 블로그 ID" value={blogId} onChange={(e) => setBlogId(e.target.value)} />
                <button onClick={analyzeByRss}>RSS 자동 분석</button>
              </div>
              <textarea
                placeholder="직접 텍스트 붙여넣기"
                value={styleText}
                onChange={(e) => setStyleText(e.target.value)}
                rows={6}
              />
              <div className="row">
                <button onClick={analyzeByText}>스타일 분석하기</button>
              </div>
              <div className="styleApplyBanner">
                분석 결과는 이 브라우저에 보관되며, 아래 스타일로 <b>상품 링크 글</b>과{' '}
                <b>초안→블로그 글</b> 생성 시 프롬프트에 반영됩니다(settings.json에 자동 저장하지 않음).
              </div>
              {blogStyle ? (
                <div className="styleGrid">
                  {[
                    ['어조', blogStyle.tone],
                    ['문체', blogStyle.style],
                    ['단락·가독성', blogStyle.paragraph],
                    ['이모지', blogStyle.emoji],
                    ['어휘', blogStyle.vocabulary],
                    ['시작 멘트', blogStyle.greeting],
                    ['마무리', blogStyle.closing],
                  ].map(([label, val]) =>
                    val ? (
                      <div key={String(label)} className="styleCell">
                        <div className="styleLabel">{label}</div>
                        <div className="styleValue">{val}</div>
                      </div>
                    ) : null,
                  )}
                  {blogStyle.characteristics && blogStyle.characteristics.length > 0 && (
                    <div className="styleCell span2">
                      <div className="styleLabel">작성 특성</div>
                      <ul className="styleChars">
                        {blogStyle.characteristics.map((c, i) => (
                          <li key={i}>{c}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {blogStyle.summary ? (
                    <div className="styleCell span2">
                      <div className="styleLabel">스타일 종합</div>
                      <div className="styleSummary">{blogStyle.summary}</div>
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="styleEmpty">RSS 또는 텍스트로 분석하면 여기에 스타일이 채워집니다.</div>
              )}
              {rssPosts.length > 0 && (
                <>
                  <h2>RSS에서 가져온 최근 글</h2>
                  <div className="rssList">
                    {rssPosts.map((p, i) => (
                      <div key={i} className="rssItem">
                        <div className="rssTitle">{p.title}</div>
                        <div className="rssBody">{p.content}</div>
                      </div>
                    ))}
                  </div>
                </>
              )}

              <h2>AI / 계정 설정</h2>
              <div className="row">
                <label>
                  <input type="radio" checked={provider === 'gemini'} onChange={() => setProvider('gemini')} /> Gemini
                </label>
                <label>
                  <input type="radio" checked={provider === 'claude'} onChange={() => setProvider('claude')} /> Claude
                </label>
                <label>
                  <input type="radio" checked={provider === 'openai'} onChange={() => setProvider('openai')} /> OpenAI
                </label>
              </div>
              <div className="row">
                <input
                  placeholder="API 키 (저장 시 settings.json에만 저장)"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                />
                <button onClick={testAI} disabled={isTestingAI}>
                  {isTestingAI ? '테스트중…' : '연결 테스트'}
                </button>
                <span className={aiTestOk === null ? 'badge' : aiTestOk ? 'badge ok' : 'badge bad'} title={aiTestMsg}>
                  {aiTestOk === null ? '미테스트' : aiTestOk ? '연결됨' : '실패'}
                </span>
              </div>
              <textarea
                placeholder="추가 지시사항 (커스텀 프롬프트)"
                value={customPrompt}
                onChange={(e) => setCustomPrompt(e.target.value)}
                rows={3}
              />

              <div className="grid2">
                <div>
                  <label>네이버 ID</label>
                  <input value={naverId} onChange={(e) => setNaverId(e.target.value)} />
                </div>
                <div>
                  <label>네이버 PW</label>
                  <input value={naverPw} onChange={(e) => setNaverPw(e.target.value)} />
                </div>
                <div>
                  <label>발행 유형</label>
                  <select value={publishType} onChange={(e) => setPublishType(e.target.value as any)}>
                    <option value="temp">임시저장</option>
                    <option value="now">즉시 발행</option>
                  </select>
                </div>
                <div>
                  <label>포스팅 간격(초)</label>
                  <input type="number" value={postDelay} onChange={(e) => setPostDelay(Number(e.target.value))} />
                </div>
                <div>
                  <label>타이핑 속도</label>
                  <input type="number" step="0.01" value={typeDelay} onChange={(e) => setTypeDelay(Number(e.target.value))} />
                </div>
              </div>

              <div className="row">
                <button onClick={saveConfig}>설정 저장</button>
                <button onClick={loadConfig}>설정 불러오기</button>
              </div>
            </div>
          )}

          {tab === 'batch' && (
            <div className="panel">
              <h2>엑셀 업로드</h2>
              <div className="row">
                <input value={excelPath} onChange={(e) => setExcelPath(e.target.value)} placeholder="excel_path" />
                <button onClick={() => refreshRows()}>불러오기</button>
              </div>
              <input
                type="file"
                accept=".xlsx"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  if (f) uploadExcel(f)
                }}
              />
              {stats && (
                <div className="stats">
                  전체 {stats.total} / 대기 {stats['대기']} / 생성완료 {stats['생성완료']} / 포스팅완료 {stats['포스팅완료']} / 오류 {stats['오류']}
                </div>
              )}
              <div className="tableWrap">
                <table>
                  <thead>
                    <tr>
                      <th>행</th>
                      <th>제목</th>
                      <th>참고내용</th>
                      <th>상태</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.row}>
                        <td>{r.row}</td>
                        <td>{r.title}</td>
                        <td>{r.hint}</td>
                        <td>{r.status}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === 'store' && (
            <div className="panel">
              <h2>네이버 스마트스토어 상품 링크 → 구매유도형 글</h2>
              {blogStyle ? (
                <div className="inlineHint">분석된 블로그 스타일이 이 글 생성에 반영됩니다.</div>
              ) : null}

              <div className="modeSwitch" role="tablist" aria-label="상품 분석 모드">
                <button
                  type="button"
                  role="tab"
                  aria-selected={!storeCompareMode}
                  className={!storeCompareMode ? 'active' : ''}
                  onClick={() => setStoreCompareMode(false)}
                  disabled={isStoreLoading}
                >
                  단일 상품
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={storeCompareMode}
                  className={storeCompareMode ? 'active' : ''}
                  onClick={() => setStoreCompareMode(true)}
                  disabled={isStoreLoading}
                >
                  두 상품 비교
                </button>
              </div>

              {storeCompareMode && (
                <p className="sectionLead">
                  비교할 두 상품의 링크를 각각 입력하세요. 네이버 스마트스토어끼리 비교를 권장합니다.
                </p>
              )}

              <div className="urlRow">
                <span className="urlLabel">{storeCompareMode ? '상품 A' : 'URL'}</span>
                <input
                  placeholder="smartstore.naver.com / shopping.naver.com 등"
                  value={storeUrl}
                  onChange={(e) => setStoreUrl(e.target.value)}
                />
                {storeCompareMode ? (
                  <button onClick={resetNaverProfile} disabled={isStoreLoading} title="네이버 인증을 처음부터 다시 받기">
                    네이버 인증 초기화
                  </button>
                ) : (
                  <button onClick={summarizeStore} disabled={isStoreLoading}>
                    {isStoreLoading ? '생성중…' : '글 생성'}
                  </button>
                )}
              </div>

              {storeCompareMode ? (
                <div className="urlRow">
                  <span className="urlLabel b">상품 B</span>
                  <input
                    placeholder="smartstore.naver.com / shopping.naver.com 등"
                    value={storeUrlB}
                    onChange={(e) => setStoreUrlB(e.target.value)}
                  />
                  <button onClick={compareStores} disabled={isStoreLoading}>
                    {isStoreLoading ? '비교중…' : '비교 글 생성'}
                  </button>
                </div>
              ) : (
                <div className="row" style={{ justifyContent: 'flex-end' }}>
                  <button onClick={resetNaverProfile} disabled={isStoreLoading} title="네이버 인증을 처음부터 다시 받기">
                    네이버 인증 초기화
                  </button>
                </div>
              )}

              <div className="infoCard">
                <div className="infoTitle">네이버 인증 안내 (한 번만 통과하면 끝)</div>
                <div className="infoBody">
                  네이버는 자동화 브라우저를 봇으로 의심해 <b>보안 확인 / 로그인 / 2단계 인증</b>을 요구하는 경우가 많습니다.
                  매번 뜨는 걸 막기 위해 <b>전용 Chrome 프로필</b>에 인증 결과를 저장합니다.
                  <br />
                  <b>처음 1회</b>: 글 생성을 누르면 Chrome 창이 뜹니다 → 화면에서 직접 보안확인/로그인/2단계 인증을 통과해 주세요.
                  통과되면 자동으로 캡처가 진행됩니다. (최대 5분 대기)
                  <br />
                  <b>다음부터</b>: 같은 프로필을 재사용하므로 인증이 거의 뜨지 않습니다.
                  <br />
                  쿠키가 꼬이거나 다른 계정으로 바꾸려면 <b>네이버 인증 초기화</b> 버튼을 누르세요.
                </div>
              </div>

              <div className="infoCard">
                <div className="infoTitle">옵션 설명</div>
                <div className="infoBody">
                  - <b>Playwright</b>: 브라우저로 상품 페이지를 실제로 열고, 상세/리뷰를 스크롤하며 스크린샷을 수집합니다.
                  상세가 이미지로 되어 있어도 반영률이 올라갑니다.
                  <br />
                  - <b>OCR</b>: 수집한 스크린샷에서 글자를 추출해(텍스트화) 스펙/주의사항 같은 “이미지 속 글”을 더 잘 반영합니다.
                  <br />
                  - <b>리뷰 요약</b>: 리뷰 탭을 열어 리뷰 문장을 발췌하고, 공통 장단점/체크포인트를 글에 반영합니다.
                  <br />
                  - <b>성공률 우선 모드</b>는 항상 켜두는 걸 권장합니다(브라우저 창을 열어 인증을 직접 통과 가능).
                </div>
              </div>

              <div className="optGrid">
                <label className="optCard">
                  <div className="optTop">
                    <input type="checkbox" checked={storeUseVisual} onChange={(e) => setStoreUseVisual(e.target.checked)} />
                    <div className="optName">상세 이미지까지 (Playwright)</div>
                    <span className="optBadge">추천</span>
                  </div>
                  <div className="optDesc">상세/리뷰 화면을 캡처해 이미지 기반 정보까지 반영</div>
                </label>

                <label className={`optCard ${storeUseVisual ? '' : 'disabled'}`}>
                  <div className="optTop">
                    <input
                      type="checkbox"
                      checked={storeSuccessMode}
                      onChange={(e) => setStoreSuccessMode(e.target.checked)}
                      disabled={!storeUseVisual}
                    />
                    <div className="optName">성공률 우선 모드</div>
                    <span className="optBadge">권장</span>
                  </div>
                  <div className="optDesc">느리지만 잘 되게: 실제 브라우저 창(headful) + 느린 동작 + 재시도</div>
                </label>

                <label className={`optCard ${storeUseVisual ? '' : 'disabled'}`}>
                  <div className="optTop">
                    <input
                      type="checkbox"
                      checked={storeUseOcr}
                      onChange={(e) => setStoreUseOcr(e.target.checked)}
                      disabled={!storeUseVisual}
                    />
                    <div className="optName">OCR 텍스트 추출</div>
                  </div>
                  <div className="optDesc">이미지 속 스펙/주의사항을 텍스트로 뽑아 정확도 향상</div>
                </label>

                <label className={`optCard ${storeUseVisual ? '' : 'disabled'}`}>
                  <div className="optTop">
                    <input
                      type="checkbox"
                      checked={storeIncludeReviews}
                      onChange={(e) => setStoreIncludeReviews(e.target.checked)}
                      disabled={!storeUseVisual}
                    />
                    <div className="optName">리뷰까지 요약 포함</div>
                  </div>
                  <div className="optDesc">공통 장점/단점·구매 전 체크포인트를 구매유도 문장에 반영</div>
                </label>
              </div>

              {isStoreLoading && (
                <div className="skeletonWrap">
                  <div className="skeletonLine w60" />
                  <div className="skeletonLine w90" />
                  <div className="skeletonLine w80" />
                  <div className="skeletonBox" />
                </div>
              )}

              {storeMeta && (
                <div className="rssList">
                  <div className="rssItem">
                    <div className="rssTitle">{storeMeta.title || '상품명'}</div>
                    <div className="rssBody">
                      요약: {storeMeta.description || '-'}
                      {'\n'}브랜드: {storeMeta.brand || '-'} / 가격(추정): {storeMeta.price || '-'}
                    </div>
                  </div>
                </div>
              )}

              {storeShots.length > 0 && (
                <>
                  <h2>캡처된 상세 이미지</h2>
                  <div className="imgGrid">
                    {storeShots.map((p, idx) => {
                      const src = `${apiBase}/uploads/${p}`
                      return (
                        <img
                          key={p}
                          src={src}
                          alt={p}
                          className="clickable"
                          onClick={() => openViewer(storeShots.map((x) => `${apiBase}/uploads/${x}`), idx)}
                        />
                      )
                    })}
                  </div>
                </>
              )}

              {storeCompareItems.length === 2 && (
                <>
                  <h2>두 상품 비교 결과</h2>
                  <p className="sectionLead">아래 카드는 추출된 메타와 캡처 미리보기입니다. 본문은 하단 「생성 결과」에서 확인하세요.</p>
                  <div className="compareGrid">
                    {storeCompareItems.map((it) => (
                      <div className={`compareCard ${it.label.toLowerCase()}`} key={it.label}>
                        <div className="cardHead">
                          <span className="cardLabel">{it.label}</span>
                          <span className="cardTitle" title={it.meta?.title || '상품명'}>
                            {it.meta?.title || '상품명'}
                          </span>
                        </div>
                        <div className="cardMeta">
                          <span className="k">요약</span>
                          <span className="v">{it.meta?.description || '-'}</span>
                          <span className="k">브랜드</span>
                          <span className="v">{it.meta?.brand || '-'}</span>
                          <span className="k">가격</span>
                          <span className="v">{it.meta?.price || '-'}</span>
                        </div>
                        {it.screenshots && it.screenshots.length > 0 && (
                          <div className="cardThumbs">
                            {it.screenshots.slice(0, 4).map((p, idx) => (
                              <img
                                key={p}
                                src={`${apiBase}/uploads/${p}`}
                                alt={p}
                                onClick={() =>
                                  openViewer(it.screenshots.map((x) => `${apiBase}/uploads/${x}`), idx)
                                }
                              />
                            ))}
                          </div>
                        )}
                        <a className="cardLink" href={it.url} target="_blank" rel="noreferrer noopener">
                          {it.url}
                        </a>
                      </div>
                    ))}
                  </div>
                </>
              )}

              <h2>생성 결과(마크다운)</h2>
              <div className="row">
                <button onClick={startDraftFromStore} disabled={!storeMd.trim()}>
                  초안작성하기
                </button>
                <button
                  type="button"
                  onClick={clearStoreGenerationResult}
                  disabled={!storeMd.trim() && storeShots.length === 0 && storeCompareItems.length === 0}
                >
                  결과 지우기
                </button>
                <div style={{ fontSize: 12, color: '#6b7280' }}>
                  생성된 결과를 초안으로 가져와서 이미지와 함께 “초안→블로그 글”에서 편집/변환합니다.
                </div>
              </div>
              <textarea value={storeMd} onChange={(e) => setStoreMd(e.target.value)} rows={14} />
              <h2>미리보기</h2>
              <div className="preview">
                <ReactMarkdown>{storeMd || ''}</ReactMarkdown>
              </div>
            </div>
          )}

          {tab === 'convert' && (
            <div className="panel">
              <h2>사진 + 초안 → 실제 블로그 글로 변환</h2>
              {blogStyle ? (
                <div className="inlineHint">분석된 블로그 스타일이 변환 결과에 반영됩니다.</div>
              ) : null}
              <div className="row">
                <input placeholder="글 제목" value={draftTitle} onChange={(e) => setDraftTitle(e.target.value)} />
                <button onClick={convertDraft} disabled={isConverting}>
                  {isConverting ? '변환중…' : '변환하기'}
                </button>
              </div>

              <textarea
                placeholder="초안을 붙여넣으세요 (메모/문장/개요/말투 그대로 OK)"
                value={draftText}
                onChange={(e) => setDraftText(e.target.value)}
                rows={10}
              />

              {draftServerMediaPaths.length > 0 && (
                <>
                  <h2>연결된 이미지/캡처(상품 링크에서 가져옴)</h2>
                  <div className="imgGrid">
                    {draftServerMediaPaths.map((p, idx) => (
                      <div key={p} style={{ position: 'relative' }}>
                        <img
                          src={`${apiBase}/uploads/${p}`}
                          alt={p}
                          className="clickable"
                          onClick={() =>
                            openViewer(draftServerMediaPaths.map((x) => `${apiBase}/uploads/${x}`), idx)
                          }
                        />
                        <button
                          type="button"
                          className="iconBtn"
                          style={{ position: 'absolute', top: 8, right: 8 }}
                          onClick={() => setDraftServerMediaPaths((arr) => arr.filter((x) => x !== p))}
                        >
                          삭제
                        </button>
                      </div>
                    ))}
                  </div>
                </>
              )}

              <div className="row">
                <div className="imgPicker">
                  <div className="imgPickerRow">
                    <input
                      type="file"
                      accept="image/*,video/*"
                      multiple
                      onChange={(e) => {
                        const files = Array.from(e.target.files || [])
                        addDraftMedia(files)
                        // 같은 파일 재선택 가능하게 reset
                        e.currentTarget.value = ''
                      }}
                    />
                    <div className="hint">선택됨: {draftMediaPreviews.length}개 (추가 선택 가능)</div>
                  </div>
                  {draftMediaPreviews.length > 0 && (
                    <div className="thumbGrid">
                      {draftMediaPreviews.map((p) => (
                        <div className="thumbCard" key={p.id}>
                          {p.kind === 'video' ? <video src={p.url} controls /> : <img src={p.url} alt={p.file.name} />}
                          <div className="thumbMeta">
                            <span title={p.file.name}>{p.file.name}</span>
                            <button className="iconBtn" onClick={() => removeDraftMedia(p.id)} type="button">
                              삭제
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              <h2>변환 결과(마크다운)</h2>
              <textarea
                value={converted}
                onChange={(e) => setConverted(e.target.value)}
                rows={14}
                placeholder="변환 결과가 여기에 표시됩니다"
              />

              <h2>미리보기</h2>
              {convertedImages.length > 0 && (
                <div className="imgGrid">
                  {convertedImages.map((name) => (
                    <img key={name} src={`${apiBase}/uploads/images/${name}`} alt={name} />
                  ))}
                </div>
              )}
              <div className="preview">
                <ReactMarkdown>{converted || ''}</ReactMarkdown>
              </div>

              <div className="row">
                <button type="button" onClick={clearDraftConversionResult} disabled={!converted.trim()}>
                  변환 결과 지우기
                </button>
                <button
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(converted || '')
                      setStatus('클립보드에 복사 완료')
                    } catch {
                      setStatus('복사 실패(브라우저 권한 확인)')
                    }
                  }}
                >
                  결과 복사
                </button>
                <button
                  onClick={() => {
                    setDraftTitle('')
                    setDraftText('')
                    setDraftMedia([])
                    for (const p of draftMediaPreviews) URL.revokeObjectURL(p.url)
                    setDraftMediaPreviews([])
                    setDraftServerMediaPaths([])
                    setConverted('')
                    setConvertedImages([])
                    setStatus('초기화 완료')
                  }}
                >
                  초기화
                </button>
              </div>
            </div>
          )}

          {tab === 'logs' && (
            <div className="panel">
              <h2>로그</h2>
              <div className="logBox">
                {logs.map((l, i) => (
                  <div key={i} className="logLine">
                    {l}
                  </div>
                ))}
              </div>
              <div className="row">
                <button onClick={refreshLogs}>새로고침</button>
              </div>
            </div>
          )}
        </main>
      </div>

      <footer className="status">{status}</footer>
    </div>
  )
}

export default App
