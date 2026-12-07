import { productCardHTML } from './productCard.js'
import { escapeHtml } from '../escape.js'
import { openOverlay, closeOverlay } from '../overlay.js'
import { loadSoldoutIds } from '../soldout.js'
import sizeChartFiles from 'virtual:size-charts'

const PAGE_SIZE = 20
const BACK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>`


function skeletonCards() {
  return Array.from({ length: 6 }, () => `
    <div class="product-card-skeleton">
      <div class="product-card-skeleton__thumb skeleton"></div>
      <div class="product-card-skeleton__line skeleton"></div>
      <div class="product-card-skeleton__line--short skeleton"></div>
    </div>`).join('')
}

function sizeChartCardHTML(urls) {
  const encoded = encodeURIComponent(JSON.stringify(urls))
  const label = urls.length > 1 ? `사이즈표 (${urls.length}장)` : '사이즈표'
  return `
    <div class="product-card size-chart-card" data-size-charts="${encoded}" role="button" tabindex="0">
      <div class="product-card__thumb-wrap">
        <img class="product-card__thumb"
          src="${escapeHtml(urls[0])}"
          alt="사이즈표"
          loading="lazy"
          onerror="this.style.opacity='0'"
        >
      </div>
      <div class="product-card__info">
        <div class="product-card__name">${label}</div>
        <div class="product-card__bottom">
          <span class="product-card__price" style="color:#888;font-size:0.8em">클릭하여 크게 보기</span>
        </div>
      </div>
    </div>`
}

const FALLBACK_SIZE_CHART = 'data/size-charts/아동복토탈_참고.jpg'
const SIZE_CHART_EXTS = ['jpg', 'jpeg', 'png', 'webp']

// public/data/size-charts 에 있는 파일 이름 목록은 빌드할 때 들어온다 (vite.config.js 의 'virtual:size-charts').
// 예전에는 이미지 주소를 하나씩 불러 보며 찾았는데, 자체 사이즈표가 없는 브랜드는 16번을 실패한 뒤에야 카드가 떠서
// 이미 보이던 상품들이 한 칸씩 밀렸다. 목록으로 바로 찾으면 상품과 함께 처음부터 그릴 수 있다.
// 한글 파일 이름은 자모가 풀린 형태로 저장돼 있을 수 있어, 찾을 때는 합친 형태(NFC)로 맞추고 주소에는 실제 이름을 쓴다
const sizeChartByName = new Map(sizeChartFiles.map(file => [file.normalize('NFC'), file]))

function sizeChartUrl(base) {
  for (const ext of SIZE_CHART_EXTS) {
    const file = sizeChartByName.get(`${base}.${ext}`)
    if (file) return `data/size-charts/${encodeURIComponent(file)}`
  }
  return null
}

// 브랜드명.jpg 한 장, 없으면 브랜드명_1.jpg 부터 이어지는 여러 장, 그것도 없으면 공통 참고표
function findSizeChart(brandId) {
  const name = brandId.normalize('NFC')
  const single = sizeChartUrl(name)
  if (single) return [single]

  const results = []
  for (let n = 1; n <= 10; n++) {
    const url = sizeChartUrl(`${name}_${n}`)
    if (!url) break
    results.push(url)
  }
  return results.length ? results : [FALLBACK_SIZE_CHART]
}

export async function renderBrand(app, brandId, initialShown = 0) {
  app.innerHTML = `
    <div class="header">
      <button class="header__logo" aria-label="홈으로">마이슈슈</button>
      <div class="header__nav">
        <button class="header__back" id="back-btn" aria-label="뒤로가기">
          ${BACK_SVG}브랜드
        </button>
        <span class="header__title">${escapeHtml(brandId)}</span>
      </div>
    </div>
    <div class="page">
      <div class="product-grid" id="product-grid">
        ${skeletonCards()}
      </div>
      <div class="load-more-sentinel" id="load-more-sentinel"></div>
    </div>`

  document.getElementById('back-btn').addEventListener('click', () => {
    location.hash = '#/'
  })

  // 응답을 기다리는 동안 다른 화면으로 넘어갔으면, 늦게 온 응답이 지금 화면을 건드리지 않게 버린다
  const grid = document.getElementById('product-grid')
  const sentinel = document.getElementById('load-more-sentinel')

  let products, soldoutIds
  try {
    const [productsRes, soldout] = await Promise.all([
      fetch(`data/i54/brands/${encodeURIComponent(brandId)}.json`),
      loadSoldoutIds(),
    ])
    if (!productsRes.ok) throw new Error(`HTTP ${productsRes.status}`)
    products = await productsRes.json()
    soldoutIds = soldout.ids
  } catch (e) {
    if (grid.isConnected) {
      grid.innerHTML = `<div class="state-error" style="grid-column:1/-1">데이터를 불러오지 못했습니다.</div>`
    }
    return
  }
  if (!grid.isConnected) return

  if (!products.length) {
    grid.innerHTML = `<div class="state-empty" style="grid-column:1/-1">상품이 없습니다.</div>`
    return
  }

  products = products.slice().reverse().sort((a, b) => (b.mfg_date || '').localeCompare(a.mfg_date || ''))

  let shown = 0

  function renderMore() {
    const batch = products.slice(shown, shown + PAGE_SIZE)
    batch.forEach(p => {
      grid.insertAdjacentHTML('beforeend', productCardHTML(p, brandId, soldoutIds))
    })
    shown += batch.length
  }

  grid.innerHTML = ''
  const pagesToRestore = initialShown > 0 ? Math.ceil(initialShown / PAGE_SIZE) : 1
  for (let i = 0; i < pagesToRestore && shown < products.length; i++) renderMore()

  // 사이즈표 카드는 상품과 함께 처음부터 넣는다. 나중에 끼워 넣으면 보이던 상품이 한 칸씩 밀려 엉뚱한 상품이 눌린다
  grid.insertAdjacentHTML('afterbegin', sizeChartCardHTML(findSizeChart(brandId)))

  const observer = new IntersectionObserver(entries => {
    // 알림이 한꺼번에 여러 개 올 수 있다("안 보임, 보임"). 첫 번째만 보면 지금은 보이는데도 그리지 않고,
    // 끝 표시가 화면에 머무는 동안에는 알림이 다시 오지 않아 목록이 중간에서 멈춘다. 마지막(지금 상태)을 본다
    if (!entries[entries.length - 1].isIntersecting || shown >= products.length) return
    renderMore()
    // 한 묶음을 더 그려도 끝이 여전히 화면 안이면(아주 큰 화면) 감시자가 다시 알려 주지 않아 목록이 거기서 멈춘다.
    // 다시 걸어 한 번 더 확인하게 한다
    observer.unobserve(sentinel)
    observer.observe(sentinel)
  }, { rootMargin: '200px' })
  observer.observe(sentinel)

  function openSizeCharts(card) {
    const urls = JSON.parse(decodeURIComponent(card.dataset.sizeCharts))
    const modal = document.createElement('div')
    modal.className = 'sizechart-modal'
    modal.innerHTML = `
      <button class="sizechart-modal__close" aria-label="닫기">✕</button>
      <div class="sizechart-modal__inner">
        ${urls.map(u => `<img class="sizechart-modal__img" src="${escapeHtml(u)}" alt="사이즈표">`).join('')}
      </div>`
    modal.querySelector('.sizechart-modal__close').addEventListener('click', closeOverlay)
    // 사진 바깥(어두운 곳)을 누르면 닫는다. 안쪽 영역이 창 전체를 덮고 있어 "창 자체를 눌렀는지"로는 알 수 없다
    modal.addEventListener('click', e => { if (!e.target.closest('.sizechart-modal__img, .sizechart-modal__close')) closeOverlay() })
    openOverlay(modal, { closeOnEscape: true })
  }

  grid.addEventListener('click', e => {
    const sizeCard = e.target.closest('[data-size-charts]')
    if (sizeCard) { openSizeCharts(sizeCard); return }
    const card = e.target.closest('[data-href]')
    if (!card) return
    location.hash = card.dataset.href
  })

  grid.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') {
      const sizeCard = e.target.closest('[data-size-charts]')
      if (sizeCard) { openSizeCharts(sizeCard); return }
      const card = e.target.closest('[data-href]')
      if (!card) return
      location.hash = card.dataset.href
    }
  })

  return () => shown
}
