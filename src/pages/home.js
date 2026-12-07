import { escapeHtml } from '../escape.js'
import { productCardHTML } from './productCard.js'

const BACK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>`

const CHOSEONG = ['ㄱ','ㄲ','ㄴ','ㄷ','ㄸ','ㄹ','ㅁ','ㅂ','ㅃ','ㅅ','ㅆ','ㅇ','ㅈ','ㅉ','ㅊ','ㅋ','ㅌ','ㅍ','ㅎ']
const NORMALIZE  = { 'ㄲ':'ㄱ', 'ㄸ':'ㄷ', 'ㅃ':'ㅂ', 'ㅆ':'ㅅ', 'ㅉ':'ㅈ' }
const SECTION_ORDER = ['ㄱ','ㄴ','ㄷ','ㄹ','ㅁ','ㅂ','ㅅ','ㅇ','ㅈ','ㅊ','ㅋ','ㅌ','ㅍ','ㅎ',
  ...'ABCDEFGHIJKLMNOPQRSTUVWXYZ', '#']

function getInitial(name) {
  const code = name.charCodeAt(0)
  if (code >= 0xAC00 && code <= 0xD7A3) {
    const cho = CHOSEONG[Math.floor((code - 0xAC00) / 28 / 21)]
    return NORMALIZE[cho] || cho
  }
  const upper = name[0].toUpperCase()
  if (upper >= 'A' && upper <= 'Z') return upper
  return '#'
}

function formatDate(iso) {
  if (!iso) return ""
  const d = new Date(iso)
  if (isNaN(d)) return iso.slice(0, 10)
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}/${mm}/${dd}`
}

function skeletonCards() {
  return `<div class="brand-grid">${Array.from({ length: 6 }, () => `
    <div class="brand-card-skeleton">
      <div class="brand-card-skeleton__preview skeleton"></div>
      <div class="brand-card-skeleton__line skeleton"></div>
      <div class="brand-card-skeleton__line--short skeleton"></div>
    </div>`).join("")}</div>`
}

function brandCardHTML(brand) {
  const previews = brand.preview_thumbnails || []
  let previewHTML
  if (previews.length >= 3) {
    previewHTML = `
      <div class="brand-card__mosaic">
        <div class="brand-card__mosaic-main">
          <img src="${escapeHtml(previews[0])}" alt="" loading="lazy" onerror="this.parentElement.style.background='#ede8e2'">
        </div>
        <div class="brand-card__mosaic-side">
          <div class="brand-card__mosaic-cell">
            <img src="${escapeHtml(previews[1])}" alt="" loading="lazy" onerror="this.parentElement.style.background='#ede8e2'">
          </div>
          <div class="brand-card__mosaic-cell">
            <img src="${escapeHtml(previews[2])}" alt="" loading="lazy" onerror="this.parentElement.style.background='#ede8e2'">
          </div>
        </div>
      </div>`
  } else if (previews.length > 0) {
    previewHTML = `
      <div class="brand-card__thumbs">
        ${previews.map(url => `
          <div class="brand-card__thumb-cell">
            <img src="${escapeHtml(url)}" alt="" loading="lazy" onerror="this.parentElement.style.background='#ede8e2'">
          </div>`).join("")}
      </div>`
  } else {
    previewHTML = `<div class="brand-card__no-preview"></div>`
  }
  return `
    <div class="brand-card" data-brand="${encodeURIComponent(brand.id)}" role="button" tabindex="0">
      ${previewHTML}
      <div class="brand-card__info">
        <div class="brand-card__name">${escapeHtml(brand.name)}</div>
        <div class="brand-card__meta">
          <span class="brand-card__count">${Number(brand.total) || 0}개</span>
          <span class="brand-card__date">${escapeHtml(formatDate(brand.latest_mfg_date))}</span>
        </div>
      </div>
    </div>`
}

let sortMode = 'date'
let searchQuery = ''
let preSearchScrollY = 0

// 홈이 지금 검색 결과를 보여 주는 상태인지 (상세의 뒤로가기 버튼 글자를 정할 때 쓴다)
export function isSearchActive() {
  return !!searchQuery.trim()
}

export function resetHomeState() {
  sortMode = 'date'
  searchQuery = ''
  searchShown = { query: '', count: 0 }
}

// 검색 결과는 이만큼씩 나눠 그린다. "티"처럼 넓은 검색어는 결과가 2,500개를 넘어, 한꺼번에 그리면 화면이 몇 초 멈춘다
const SEARCH_PAGE_SIZE = 60
// 지금 그려 둔 검색 결과 수. 상세에 다녀와 같은 검색을 다시 그릴 때 같은 만큼 그려야 보던 위치로 돌아갈 수 있다
let searchShown = { query: '', count: 0 }

let searchIndexPromise = null
function loadSearchIndex() {
  if (!searchIndexPromise) {
    searchIndexPromise = fetch('data/search_index.json').then(res => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      return res.json()
    }).catch(e => {
      // 실패한 결과를 붙들고 있으면 새로고침 전까지 검색이 계속 실패한다. 비워 두어 다음 검색 때 다시 받는다
      searchIndexPromise = null
      throw e
    })
  }
  return searchIndexPromise
}

let soldoutPromise = null
function loadSoldout() {
  if (!soldoutPromise) {
    soldoutPromise = fetch('data/soldout.json')
      .then(res => res.ok ? res.json() : [])
      .then(arr => new Set(arr.map(String)))
      .catch(() => {
        soldoutPromise = null // 못 받았으면 이번만 품절 표시 없이 보여 주고, 다음 검색 때 다시 받는다
        return new Set()
      })
  }
  return soldoutPromise
}

function searchProducts(items, query) {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (!tokens.length) return []
  return items
    .filter(item => {
      const haystack = `${item.brand} ${item.name}`.toLowerCase()
      return tokens.every(t => haystack.includes(t))
    })
    .sort((a, b) => (b.mfg_date || '').localeCompare(a.mfg_date || ''))
}

export async function renderHome(app) {
  app.innerHTML = `
    <div class="home-header">
      <div class="home-header__logo">마이슈슈</div>
      <div class="home-controls">
        <button class="home-search-btn" id="search-btn" aria-label="검색">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="18" height="18"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
        </button>
        <div class="home-search${searchQuery ? ' home-search--expanded' : ' home-search--hidden'}" id="home-search-wrap">
          <input class="home-search__input" id="search-input" type="search" placeholder="브랜드명 또는 상품명 검색" autocomplete="off">
          <button class="home-search__clear${searchQuery ? '' : ' home-search__clear--hidden'}" id="search-clear" aria-label="검색어 지우기">✕</button>
        </div>
        <div class="sort-toggle" id="sort-toggle"${searchQuery ? ' style="display:none"' : ''}>
          <button class="sort-toggle__btn${sortMode === 'alpha' ? ' sort-toggle__btn--active' : ''}" data-sort="alpha">ㄱㄴㄷ</button>
          <button class="sort-toggle__btn${sortMode === 'date' ? ' sort-toggle__btn--active' : ''}" data-sort="date">최신순</button>
        </div>
      </div>
    </div>
    <div id="search-nav"></div>
    <div class="page" id="brand-list">
      ${skeletonCards()}
    </div>
    <div class="scroll-index" id="scroll-index"></div>`

  const list = document.getElementById("brand-list")

  // 브랜드 목록은 받기 시작만 해 두고, 맨 아래에서 기다린다. 먼저 기다리면 받는 동안(느린 연결에서는 홈에 돌아올 때마다)
  // 검색 버튼과 정렬 버튼이 눌리지 않는다. 버튼을 먼저 살리고, 목록이 필요한 곳은 아직 못 받았으면 뼈대만 보여 준다
  const brandsRequest = fetch("data/brands.json").then(res => {
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    return res.json()
  })
  let brands = null          // 받기 전에는 null
  let brandsFailed = false
  let loading = true
  let acted = false          // 목록을 받는 동안 사용자가 검색하거나 정렬을 바꿨는지
  let exitedWhileLoading = false   // 그중 마지막으로 한 일이 "검색을 나감"인지 (목록이 도착하면 검색 전 자리로 옮긴다)

  const indexEl     = document.getElementById("scroll-index")
  const toggleEl    = document.getElementById("sort-toggle")
  const searchNavEl = document.getElementById("search-nav")

  function renderAlpha() {
    const sorted = [...brands].sort((a, b) => a.name.localeCompare(b.name, "ko"))
    const groups = new Map()
    for (const brand of sorted) {
      const key = getInitial(brand.name)
      if (!groups.has(key)) groups.set(key, [])
      groups.get(key).push(brand)
    }
    const sections = SECTION_ORDER.filter(s => groups.has(s))

    list.classList.add("page--indexed")
    list.innerHTML = sections.map(s => `
      <section class="brand-section" data-section="${s}">
        <div class="brand-section__header">${s}</div>
        <div class="brand-grid">
          ${groups.get(s).map(brandCardHTML).join("")}
        </div>
      </section>`).join("")

    indexEl.innerHTML = sections.map(s =>
      `<span class="scroll-index__item" data-section="${s}">${s}</span>`
    ).join("")
    indexEl.style.display = ""
    positionIndex()
  }

  function renderDate() {
    const sorted = [...brands].sort((a, b) => {
      const da = a.latest_mfg_date ? new Date(a.latest_mfg_date) : new Date(0)
      const db = b.latest_mfg_date ? new Date(b.latest_mfg_date) : new Date(0)
      return db - da
    })

    list.classList.remove("page--indexed")
    list.innerHTML = `<div class="brand-grid">${sorted.map(brandCardHTML).join("")}</div>`
    indexEl.innerHTML = ""
    indexEl.style.display = "none"
  }

  // 브랜드 목록 대신 안내(받는 중·실패·없음)를 보여 준다
  function showState(html) {
    list.classList.remove("page--indexed")
    indexEl.innerHTML = ""
    indexEl.style.display = "none"
    list.innerHTML = html
  }

  function renderList() {
    if (brandsFailed) showState(`<div class="state-error">데이터를 불러오지 못했습니다.</div>`)
    else if (!brands) showState(skeletonCards())
    else if (!brands.length) showState(`<div class="state-empty">브랜드 정보가 없습니다.</div>`)
    else if (sortMode === 'alpha') renderAlpha()
    else renderDate()
  }

  // 인덱스를 #app 오른쪽 엣지 기준으로 위치 조정 (스크롤바 겹침 방지)
  function positionIndex() {
    if (!indexEl.isConnected) { window.removeEventListener("resize", positionIndex); return }
    const appRight = document.getElementById("app").getBoundingClientRect().right
    indexEl.style.right = Math.max(4, window.innerWidth - appRight + 4) + "px"
  }
  positionIndex()
  window.addEventListener("resize", positionIndex, { passive: true })

  // 머리글은 화면 위에 고정돼 있다. 화면 맨 위가 아니라 머리글 아래가 실제로 보이는 맨 위이므로,
  // 색인으로 옮길 자리와 "지금 보는 글자"는 머리글 높이만큼 내려서 잡는다 (안 그러면 글자 제목과 첫 줄이 머리글에 가려진다)
  const INDEX_GAP = 8
  const headerHeight = () => {
    const header = document.querySelector(".home-header")
    return header ? header.offsetHeight : 0
  }

  // 색인으로 고른 글자가 목록 끝 쪽이라 머리글 아래까지 올라오지 못할 때(페이지가 더 내려가지 않는다) 그 글자를 적어 둔다.
  // 위치만으로 고르면 머리글 아래에 걸린 앞 글자가 강조된다. arrived: 맨 아래에 닿았는지 (부드럽게 내려가는 동안에는 아직 아니다)
  let pinned = null
  const maxScrollY = () => document.documentElement.scrollHeight - window.innerHeight

  // 스크롤 시 현재 섹션 하이라이트
  function updateActive() {
    if (!list.isConnected) {
      window.removeEventListener("scroll", updateActive)
      return
    }
    if (sortMode !== 'alpha') return
    let active = null
    // 머리글 바로 아래에 걸린 섹션이 "지금 보는 글자"다 (scrollToSection 이 맞춰 주는 자리보다 조금 넉넉하게)
    const line = headerHeight() + INDEX_GAP + 8
    for (const sec of list.querySelectorAll(".brand-section")) {
      if (sec.getBoundingClientRect().top <= line) active = sec.dataset.section
    }
    // 검색 결과를 보는 동안에는 건드리지 않는다 (색인이 숨어 있고, 검색을 나가면 보던 자리로 돌아온다)
    if (pinned && !list.classList.contains("page--search")) {
      if (window.scrollY >= maxScrollY() - 2) {
        pinned.arrived = true
        active = pinned.key
      } else if (pinned.arrived) {
        pinned = null   // 맨 아래에서 다시 올라갔다: 위치로 고른다
      }
    }
    indexEl.querySelectorAll(".scroll-index__item").forEach(el =>
      el.classList.toggle("scroll-index__item--active", el.dataset.section === active)
    )
  }
  window.addEventListener("scroll", updateActive, { passive: true })

  // 플로팅 버블 (드래그 중 현재 글자 표시)
  const bubble = document.createElement("div")
  bubble.className = "scroll-index__bubble"
  document.getElementById("app").appendChild(bubble)

  let bubbleTimer = null
  let dragSection = null

  function showBubble(text) {
    clearTimeout(bubbleTimer)
    bubble.textContent = text
    bubble.classList.add("scroll-index__bubble--visible")
  }
  function hideBubble() {
    bubbleTimer = setTimeout(() => bubble.classList.remove("scroll-index__bubble--visible"), 120)
  }

  // 인덱스 클릭
  function scrollToSection(key, instant = false) {
    const target = list.querySelector(`[data-section="${key}"]`)
    if (!target) return
    const top = target.getBoundingClientRect().top + window.scrollY - headerHeight() - INDEX_GAP
    pinned = top > maxScrollY() ? { key, arrived: false } : null
    window.scrollTo({ top, behavior: instant ? "instant" : "smooth" })
    updateActive()   // 이미 맨 아래에 있으면 스크롤이 일어나지 않아 강조가 바뀌지 않는다
  }

  indexEl.addEventListener("click", e => {
    const item = e.target.closest(".scroll-index__item")
    if (item) scrollToSection(item.dataset.section)
  })

  // 모바일: 드래그
  indexEl.addEventListener("touchstart", e => {
    const item = e.target.closest(".scroll-index__item")
    if (!item) return
    dragSection = item.dataset.section
    showBubble(dragSection)
  }, { passive: true })

  indexEl.addEventListener("touchmove", e => {
    e.preventDefault()
    const touch = e.touches[0]
    const el = document.elementFromPoint(touch.clientX, touch.clientY)
    const item = el?.closest(".scroll-index__item")
    if (!item) return
    const key = item.dataset.section
    if (key === dragSection) return
    dragSection = key
    showBubble(key)
    navigator.vibrate?.(6)
    scrollToSection(key, true)
  }, { passive: false })

  // 터치가 끝나지 않고 취소되는 경우(화면 가장자리 뒤로가기 동작, 전화·알림 등)에도 풍선을 지운다
  const endDrag = () => {
    dragSection = null
    hideBubble()
  }
  indexEl.addEventListener("touchend", endDrag)
  indexEl.addEventListener("touchcancel", endDrag)

  // 정렬 토글
  toggleEl.addEventListener("click", e => {
    const btn = e.target.closest(".sort-toggle__btn")
    if (!btn) return
    const mode = btn.dataset.sort
    if (mode === sortMode) return
    if (loading) { acted = true; exitedWhileLoading = false }
    sortMode = mode
    toggleEl.querySelectorAll(".sort-toggle__btn").forEach(b =>
      b.classList.toggle("sort-toggle__btn--active", b.dataset.sort === mode)
    )
    pinned = null
    window.scrollTo({ top: 0, behavior: "instant" })
    renderList()
    updateActive()
  })

  // 검색
  const searchInput = document.getElementById("search-input")
  const searchClear = document.getElementById("search-clear")
  const searchBtn   = document.getElementById("search-btn")
  const searchWrap  = document.getElementById("home-search-wrap")
  let searchDebounce = null

  function openSearch() {
    preSearchScrollY = window.scrollY
    searchWrap.classList.remove("home-search--hidden")
    searchWrap.classList.add("home-search--expanded")
    toggleEl.style.display = "none"
    searchInput.focus()
  }

  function closeSearch() {
    searchWrap.classList.add("home-search--hidden")
    searchWrap.classList.remove("home-search--expanded")
    toggleEl.style.display = ""
  }

  searchBtn.addEventListener("click", () => {
    if (searchQuery) return
    if (searchWrap.classList.contains("home-search--hidden")) {
      openSearch()
    } else {
      // 방금 입력한 글자의 검색이 아직 대기 중이면 취소하고 입력도 비운다.
      // 그대로 두면 검색창을 닫은 뒤에 검색이 실행돼, 입력창 없이 결과만 뜬다
      clearTimeout(searchDebounce)
      searchInput.value = ""
      searchClear.classList.add("home-search__clear--hidden")
      closeSearch()
    }
  })

  searchInput.value = searchQuery

  function searchResultsHeaderHTML() {
    return `
      <div class="header search-results__header">
        <button class="header__back" id="search-back-btn" aria-label="뒤로가기">
          ${BACK_SVG}홈
        </button>
        <span class="header__title">검색결과</span>
      </div>`
  }

  function exitSearch() {
    clearTimeout(searchDebounce)
    searchInput.value = ""
    closeSearch()
    runSearch("")
  }

  let shownQuery = searchQuery  // 지금 화면에 결과를 보여 주고 있는(보여 주려는) 검색어
  let searchObserver = null     // 검색 결과를 아래로 내릴 때 다음 묶음을 그리는 감시자

  async function runSearch(query) {
    // 검색 중이 아닌데 빈 검색어(공백만 입력, 아무것도 안 치고 ✕)가 오면 할 일이 없다.
    // 그대로 진행하면 브랜드 목록을 통째로 다시 그리고 검색창을 열었던 자리로 화면이 튄다
    if (!query.trim() && !searchQuery.trim() && !list.classList.contains("page--search")) {
      searchClear.classList.toggle("home-search__clear--hidden", !query)
      return
    }
    if (loading) { acted = true; exitedWhileLoading = !query.trim() }
    // 검색을 나갈 때 돌아갈 자리는 검색을 시작하는 순간의 위치다. 검색창을 열 때만 적어 두면, 검색창을 연 채
    // 검색어를 지우고 브랜드 목록을 내려 보다가 다시 검색했을 때 검색창을 처음 연 자리로 돌아간다
    if (query.trim() && !searchQuery.trim()) preSearchScrollY = window.scrollY
    // 공백만 입력한 것은 검색어가 없는 것으로 본다 (검색어가 있다고 기억하면 검색 아이콘이 잠긴다)
    searchQuery = query.trim() ? query : ""
    searchClear.classList.toggle("home-search__clear--hidden", !query)

    if (!query.trim()) {
      if (searchWrap.classList.contains("home-search--hidden")) {
        toggleEl.style.display = ""
      }
      searchNavEl.innerHTML = ""
      list.classList.remove("page--search")
      // 검색을 나갔으면 "몇 개까지 그렸는지"도 잊는다. 남겨 두면 같은 단어를 다시 칠 때 전에 내렸던 수백 개를 한 번에 그린다
      searchShown = { query: "", count: 0 }
      renderList()
      window.scrollTo({ top: preSearchScrollY, behavior: "instant" })
      updateActive()
      return
    }

    toggleEl.style.display = "none"
    indexEl.style.display = "none"
    list.classList.remove("page--indexed")
    const enteringSearch = !list.classList.contains("page--search")
    // 검색어를 바꾸면 새 결과를 맨 위부터 보여 준다 (그대로 두면 앞 검색에서 내려 둔 위치에서 새 결과가 보인다)
    const queryChanged = query !== shownQuery
    shownQuery = query
    list.classList.add("page--search")
    searchNavEl.innerHTML = searchResultsHeaderHTML()
    searchNavEl.style.top = document.querySelector('.home-header').offsetHeight + 'px'
    list.innerHTML = `<div class="state-empty">검색 중...</div>`
    if (enteringSearch || queryChanged) window.scrollTo({ top: 0, behavior: "instant" })

    let items, soldoutIds
    try {
      [items, soldoutIds] = await Promise.all([loadSearchIndex(), loadSoldout()])
    } catch (e) {
      // 받는 사이 검색을 나갔거나 검색어가 바뀌었으면, 늦게 온 실패로 지금 화면(브랜드 목록)을 덮지 않는다
      if (searchInput.value !== query) return
      list.innerHTML = `<div class="state-error">검색 데이터를 불러오지 못했습니다.</div>`
      return
    }

    if (searchInput.value !== query) return

    if (searchObserver) { searchObserver.disconnect(); searchObserver = null }
    const results = searchProducts(items, query)
    if (!results.length) {
      searchShown = { query: "", count: 0 }
      list.innerHTML = `<div class="state-empty">검색 결과가 없습니다.</div>`
      return
    }
    // 같은 검색을 다시 그리는 경우(상세에 다녀옴)에는 전에 그려 둔 만큼, 새 검색이면 첫 묶음만 그린다
    const first = searchShown.query === query ? Math.max(searchShown.count, SEARCH_PAGE_SIZE) : SEARCH_PAGE_SIZE
    list.innerHTML = `<div class="product-grid"></div><div class="load-more-sentinel"></div>`
    const grid = list.querySelector(".product-grid")
    const sentinel = list.querySelector(".load-more-sentinel")
    let shown = 0
    const renderMore = count => {
      const batch = results.slice(shown, shown + count)
      grid.insertAdjacentHTML("beforeend", batch.map(p => productCardHTML(p, p.brand, soldoutIds)).join(""))
      shown += batch.length
      searchShown = { query, count: shown }
    }
    renderMore(first)
    const observer = new IntersectionObserver(entries => {
      // 알림이 한꺼번에 여러 개 올 수 있다("안 보임, 보임"). 첫 번째만 보면 지금은 보이는데도 안 보이는 줄 알고
      // 그리지 않고, 끝 표시가 화면에 머무는 동안에는 알림이 다시 오지 않아 목록이 거기서 멈춘다. 마지막(지금 상태)을 본다
      if (!entries[entries.length - 1].isIntersecting || shown >= results.length) return
      renderMore(SEARCH_PAGE_SIZE)
      // 한 묶음을 더 그려도 끝이 여전히 화면 안이면(아주 큰 화면) 감시자가 다시 알려 주지 않는다. 다시 걸어 한 번 더 확인한다
      observer.unobserve(sentinel)
      observer.observe(sentinel)
    }, { rootMargin: "600px" })
    observer.observe(sentinel)
    searchObserver = observer
  }

  searchInput.addEventListener("input", e => {
    const value = e.target.value
    searchClear.classList.toggle("home-search__clear--hidden", !value)
    clearTimeout(searchDebounce)
    // 기다리는 사이 홈 화면을 새로 그렸거나 다른 화면으로 넘어갔으면 검색하지 않는다
    searchDebounce = setTimeout(() => { if (list.isConnected) runSearch(value) }, 200)
  })

  searchClear.addEventListener("click", () => {
    // 방금 입력한 글자의 검색이 아직 대기 중이면 취소한다. 그대로 두면 지운 뒤에 검색이 실행돼 "검색 중..."에서 멈춘다
    clearTimeout(searchDebounce)
    searchInput.value = ""
    closeSearch()
    runSearch("")
  })

  // 아래에서 검색 데이터를 기다리기 전에 버튼들을 먼저 살려 둔다.
  // 기다린 뒤에 붙이면, 받는 동안(첫 검색은 수 초) "홈" 버튼과 브랜드 카드가 눌리지 않는다
  searchNavEl.addEventListener("click", e => {
    if (e.target.closest("#search-back-btn")) exitSearch()
  })

  // 브랜드 카드 / 검색 결과 클릭
  list.addEventListener("click", e => {
    const product = e.target.closest("[data-href]")
    if (product) { location.hash = product.dataset.href; return }
    const card = e.target.closest(".brand-card")
    if (!card) return
    location.hash = `#/brand/${card.dataset.brand}`
  })

  list.addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") {
      const product = e.target.closest("[data-href]")
      if (product) { location.hash = product.dataset.href; return }
      const card = e.target.closest(".brand-card")
      if (!card) return
      location.hash = `#/brand/${card.dataset.brand}`
    }
  })

  try {
    brands = await brandsRequest
  } catch (e) {
    brandsFailed = true
  }
  loading = false
  // 응답을 기다리는 동안 다른 화면으로 넘어갔으면, 늦게 온 응답이 지금 화면을 건드리지 않게 버린다
  if (!list.isConnected) return

  if (acted) {
    // 받는 동안 사용자가 이미 검색했거나 정렬을 바꿨다. 검색 결과가 떠 있으면 그대로 두고, 아니면 받은 목록을 그린다.
    // false: 부른 쪽(main.js)이 지금 보고 있는 화면의 스크롤을 예전 위치로 옮기지 않는다
    if (!searchQuery.trim()) {
      renderList()
      // 받는 동안 검색을 나갔으면, 그때는 뼈대뿐이라 화면을 옮길 수 없었다. 목록을 그린 지금 검색 전 자리로 옮긴다
      if (exitedWhileLoading) window.scrollTo({ top: preSearchScrollY, behavior: "instant" })
      updateActive()
    } else if (!list.classList.contains("page--search")) {
      // 검색어는 남아 있는데 결과를 아직 그리지 않았다(돌아온 검색 결과). 건너뛰면 뼈대만 남는다
      await runSearch(searchQuery)
    }
    return false
  }

  if (searchQuery.trim()) {
    const query = searchQuery
    await runSearch(query)
    // 기다리는 사이 사용자가 검색을 나갔거나 검색어를 바꿨으면 false: 부른 쪽(main.js)이 스크롤을 옮기지 않는다
    if (searchInput.value !== query) return false
  } else {
    renderList()
    updateActive()
  }
  return true
}
