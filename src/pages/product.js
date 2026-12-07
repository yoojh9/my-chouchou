import { addToCart, updateCartBadge } from "../cart.js";
import { colorTagsHTML, sizeTagsHTML, relabelLegacyCartSizes, toCartItem } from "../productOptions.js";
import { openOverlay, closeOverlay } from "../overlay.js";
import { escapeHtml } from "../escape.js";
import { isSearchActive } from "./home.js";
import { loadSoldoutIds } from "../soldout.js";

const BACK_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>`;

function formatPrice(n) {
  return Number(n).toLocaleString("ko-KR") + "원";
}

// 사진을 두 번 연달아 탭하면(확대하려는 습관) 첫 탭에 열린 창이 둘째 탭에 바로 닫히고,
// 열린 창을 두 번 탭하면 닫힌 뒤 둘째 탭이 밑에 있던 사진에 닿아 다시 열린다.
// 방금 열었으면 닫는 탭을, 방금 닫았으면 여는 탭을 잠깐 무시한다. 시각은 탭이 일어난 때(e.timeStamp)로 잰다
const LIGHTBOX_TAP_GUARD_MS = 350;
let lightboxOpenedAt = -Infinity;
let lightboxClosedAt = -Infinity;

function openLightbox(imgSrc, tappedAt) {
  if (tappedAt - lightboxClosedAt < LIGHTBOX_TAP_GUARD_MS) return;
  lightboxOpenedAt = tappedAt;
  const overlay = document.createElement("div");
  overlay.className = "lightbox";
  const img = document.createElement("img");
  img.className = "lightbox__img";
  img.src = imgSrc;
  overlay.appendChild(img);
  overlay.addEventListener("click", (e) => {
    const closedAt = e.timeStamp || performance.now();
    if (closedAt - lightboxOpenedAt < LIGHTBOX_TAP_GUARD_MS) return;
    lightboxClosedAt = closedAt;
    closeOverlay();
  });
  // 창이 떠 있는 동안은 뒤 화면을 쓸 수 없고 이 창에는 누를 버튼이 없으므로, 키보드로는 Esc 로 닫는다
  openOverlay(overlay, { closeOnEscape: true });
}

function detailImageHTML(url, idx) {
  if (!url) return "";
  return `
    <div class="product-detail__img-wrap skeleton" data-img-wrap>
      <img class="product-detail__img"
        src="${escapeHtml(url)}"
        alt="상세 이미지 ${idx + 1}"
        loading="${idx === 0 ? "eager" : "lazy"}"
        data-full="${escapeHtml(url)}"
        onload="this.classList.add('is-loaded');this.closest('[data-img-wrap]').classList.remove('skeleton')"
        onerror="var w=this.closest('[data-img-wrap]');w.classList.add('is-error');w.classList.remove('skeleton');this.remove()"
      >
    </div>`;
}

function attachImageSkeletonCleanup(container) {
  container.querySelectorAll("[data-img-wrap] img").forEach((img) => {
    if (img.complete && img.naturalWidth) {
      img.classList.add("is-loaded");
      img.closest("[data-img-wrap]").classList.remove("skeleton");
    }
  });
}

// "장바구니 담기"를 빠르게 두 번 누르면(더블탭) 수량이 두 배로 담긴다. 방금 담은 직후의 탭은 무시한다
const ADD_TAP_GUARD_MS = 500

// 뒤로가기 버튼의 글자: 누르면 가는 곳의 이름
function backLabel(backHash, brandId) {
  if (backHash === "#/cart") return "장바구니";
  if (backHash === "#/") return isSearchActive() ? "검색결과" : "홈";
  // 다른 브랜드 목록에서 주소를 입력해 들어온 상세는 그 목록으로 돌아간다. 이 상품의 브랜드가 아니라 돌아갈 목록의 이름을 적는다
  if (backHash && backHash.startsWith("#/brand/")) {
    try {
      return decodeURIComponent(backHash.slice("#/brand/".length));
    } catch { /* 아래 기본값 */ }
  }
  return brandId;
}

export async function renderProduct(app, brandId, productId, backHash, onBack) {
  app.innerHTML = `
    <div class="header">
      <button class="header__logo" aria-label="홈으로">마이슈슈</button>
      <div class="header__nav">
        <button class="header__back" id="back-btn" aria-label="뒤로가기">
          ${BACK_SVG}${escapeHtml(backLabel(backHash, brandId))}
        </button>
      </div>
    </div>
    <div id="product-content" style="padding-bottom:32px">
      <div class="state-empty">불러오는 중...</div>
    </div>`;

  document.getElementById("back-btn").addEventListener("click", () => {
    if (onBack) onBack();
    else location.hash = backHash || `#/brand/${encodeURIComponent(brandId)}`;
  });

  // 응답을 기다리는 동안 다른 화면으로 넘어갔으면, 늦게 온 응답이 지금 화면을 건드리지 않게 버린다
  const content = document.getElementById("product-content");

  let allProducts, soldoutIds;
  try {
    const [productsRes, soldout] = await Promise.all([
      fetch(`data/i54/brands/${encodeURIComponent(brandId)}.full.json`),
      loadSoldoutIds(),
    ]);
    if (!productsRes.ok) throw new Error(`HTTP ${productsRes.status}`);
    allProducts = await productsRes.json();
    soldoutIds = soldout.ids;
  } catch (e) {
    if (content.isConnected)
      content.innerHTML = `<div class="state-error">데이터를 불러오지 못했습니다.</div>`;
    return;
  }
  if (!content.isConnected) return;

  const product = allProducts.find((p) => String(p.id) === String(productId));
  const isSoldout = soldoutIds.has(String(productId));

  if (!product) {
    content.innerHTML = `<div class="state-empty">상품을 찾을 수 없습니다.</div>`;
    return;
  }

  const isSale = (product.name || '').includes('(세일)');
  const displayName = isSale ? product.name.replace('(세일) ', '') : (product.name || '');

  const colors = product.colors || [];
  const sizes = product.sizes || [];

  relabelLegacyCartSizes(product);

  // 색상 1개면 자동 선택
  let selectedColor = colors.length === 1 ? colors[0].name : null;
  let selectedColorAddPrice = colors.length === 1 ? (colors[0].add_price || 0) : 0;
  let selectedSize = null;
  let selectedSizeAddPrice = 0;
  let quantity = 1;
  let lastAddAt = -Infinity;

  const detailImages = product.detail_images || [];
  const imagesHTML = detailImages.length
    ? detailImages.map((url, i) => detailImageHTML(url, i)).join("")
    : `<div style="padding:48px;text-align:center;color:#bbb;font-size:14px">이미지 없음</div>`;

  content.innerHTML = `
    <div class="product-detail__info">
      <div class="product-detail__brand">${escapeHtml(brandId)}</div>
      <div class="product-detail__name">${escapeHtml(displayName)}</div>
      ${isSoldout ? '<div class="soldout-label">품절</div>' : isSale ? '<div class="sale-label">SALE</div>' : ''}
      <div class="product-detail__prices">
        <span class="product-detail__price-sale" id="display-price">${formatPrice(product.price_sale)}</span>
      </div>
      <div class="product-detail__divider"></div>
      ${colorTagsHTML(colors)}
      ${sizeTagsHTML(sizes)}
      <div class="product-detail__qty-row">
        <span class="product-detail__qty-label">수량</span>
        <div class="qty-stepper">
          <button class="qty-stepper__btn" id="qty-minus">−</button>
          <span class="qty-stepper__num" id="qty-num">1</span>
          <button class="qty-stepper__btn" id="qty-plus">+</button>
        </div>
      </div>
      <button class="product-detail__cart-btn" id="cart-btn" disabled>${
        colors.length > 1 ? "색상을 선택해주세요" : "사이즈를 선택해주세요"
      }</button>
    </div>
    <div class="product-detail__images">${imagesHTML}</div>`;

  attachImageSkeletonCleanup(content);

  // 자동 선택된 색상 표시
  if (selectedColor) {
    [...content.querySelectorAll(".product-detail__color-tag")]
      .find((b) => b.dataset.color === selectedColor)
      ?.classList.add("is-selected");
  }

  function totalAddPrice() {
    return selectedColorAddPrice + selectedSizeAddPrice;
  }

  function updateDisplayPrice() {
    const el = document.getElementById("display-price");
    if (!el) return;
    const add = Math.round(totalAddPrice() * 1.6);
    const unit = product.price_sale + add;
    const total = unit * quantity;
    const unitHTML = add > 0
      ? `${formatPrice(product.price_sale)}<span class="price-add"> +${formatPrice(add)}</span>`
      : formatPrice(product.price_sale);
    if (quantity > 1) {
      const grouped = add > 0
        ? `<span class="price-paren">(</span>${unitHTML}<span class="price-paren">)</span>`
        : unitHTML;
      el.innerHTML = `${grouped}<span class="price-qty"> × ${quantity}</span><span class="price-total"> = ${formatPrice(total)}</span>`;
    } else if (add > 0) {
      el.innerHTML = `${unitHTML}<span class="price-total"> = ${formatPrice(total)}</span>`;
    } else {
      el.textContent = formatPrice(product.price_sale);
    }
    el.classList.remove("price-updated");
    void el.offsetWidth;
    el.classList.add("price-updated");
  }

  function updateCartBtn() {
    const cartBtn = document.getElementById("cart-btn");
    if (!cartBtn) return;
    const needColor = colors.length > 1;
    const needSize = sizes.length > 0;
    const ready = (!needColor || selectedColor) && (!needSize || selectedSize);
    cartBtn.disabled = !ready;
    if (ready) {
      cartBtn.textContent = "장바구니 담기";
      cartBtn.classList.remove("is-added");
    } else if (needColor && !selectedColor) {
      cartBtn.textContent = "색상을 선택해주세요";
    } else {
      cartBtn.textContent = "사이즈를 선택해주세요";
    }
  }

  // 고를 색상·사이즈가 없는 상품은 처음부터 담을 수 있어야 한다 (선택할 때만 갱신하면 버튼이 계속 잠겨 있다)
  updateCartBtn();
  // 하나뿐이라 자동으로 골라진 색상에 추가금이 있으면, 아무것도 누르기 전부터 가격에 반영돼 있어야 한다
  if (totalAddPrice()) updateDisplayPrice();

  content.addEventListener("click", (e) => {
    const img = e.target.closest(".product-detail__img");
    if (img) {
      openLightbox(img.dataset.full || img.src, e.timeStamp || performance.now());
      return;
    }

    const colorTag = e.target.closest(".product-detail__color-tag[data-color]");
    if (colorTag) {
      content
        .querySelectorAll(".product-detail__color-tag")
        .forEach((b) => b.classList.remove("is-selected"));
      colorTag.classList.add("is-selected");
      selectedColor = colorTag.dataset.color;
      selectedColorAddPrice = Number(colorTag.dataset.addPrice) || 0;
      lastAddAt = -Infinity;
      updateDisplayPrice();
      updateCartBtn();
      return;
    }

    const sizeTag = e.target.closest(".product-detail__size-tag[data-size]");
    if (sizeTag) {
      content
        .querySelectorAll(".product-detail__size-tag")
        .forEach((b) => b.classList.remove("is-selected"));
      sizeTag.classList.add("is-selected");
      selectedSize = sizeTag.dataset.size;
      selectedSizeAddPrice = Number(sizeTag.dataset.addPrice) || 0;
      lastAddAt = -Infinity;
      updateDisplayPrice();
      updateCartBtn();
      return;
    }

    if (e.target.id === "qty-minus") {
      if (quantity > 1) {
        quantity--;
        lastAddAt = -Infinity;
        document.getElementById("qty-num").textContent = quantity;
        updateDisplayPrice();
        updateCartBtn();   // "담겼어요 ✓"를 지운다. 남겨 두면 바꾼 수량까지 담긴 것처럼 보인다
      }
      return;
    }

    if (e.target.id === "qty-plus") {
      quantity++;
      lastAddAt = -Infinity;
      document.getElementById("qty-num").textContent = quantity;
      updateDisplayPrice();
      updateCartBtn();
      return;
    }

    const cartBtn = e.target.closest("#cart-btn");
    if (cartBtn && !cartBtn.disabled) {
      // 옵션·수량을 바꾸면(위에서 lastAddAt 을 되돌린다) 바로 다시 담을 수 있다. 같은 것을 연달아 누른 탭만 막고,
      // 막은 탭부터 다시 0.5초를 센다 (그러지 않으면 0.3초 간격으로 세 번 누를 때 세 번째가 통과한다)
      const tappedAt = e.timeStamp || performance.now();
      const tooSoon = tappedAt - lastAddAt < ADD_TAP_GUARD_MS;
      lastAddAt = tappedAt;
      if (tooSoon) return;
      const result = addToCart(toCartItem(product, brandId, {
        color: selectedColor,
        size: selectedSize,
        addPrice: totalAddPrice(),
        quantity,
      }));
      if (result === 'added') {
        cartBtn.textContent = "담겼어요 ✓";
      } else {
        cartBtn.textContent = "수량이 추가됐어요 ✓";
      }
      cartBtn.classList.add("is-added");
      updateCartBadge();
    }
  });
}
