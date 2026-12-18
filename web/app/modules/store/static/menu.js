/* 店家頁的點餐小視窗與購物車 — 組員 B
 *
 * - 購物車存在 sessionStorage，每家店一個鍵，只存「品項編號、數量、備註」。
 *   價格與品名每次都用頁面上最新的菜單（#cart-config）計算；
 *   已售完或下架的品項會在開頁面時自動移除。
 * - 同一品項、同樣備註合併成一行；備註不同就分開。
 * - 上限（同品項加總 99 份、最多 20 行）平常不顯示，加到上限時才提示。
 * - 按「前往結帳」時把購物車轉成表單欄位（item_id／quantity／note，每行一組）送出，
 *   伺服器會再檢查一次（routes.py 的 submit_cart）。
 * - 會員在這家店有比購物車還新的訂單時（lastOrderId 變大），代表已經下單，自動清空購物車。
 */
(function () {
  "use strict";

  const configEl = document.getElementById("cart-config");
  const panel = document.getElementById("cart-panel");
  if (!configEl || !panel) return;

  const config = JSON.parse(configEl.textContent);
  const items = config.items;
  const limits = config.limits;
  const canOrder = config.isOpen && config.role !== "store";
  const isMember = config.role === "member";
  const lastOrderId = config.lastOrderId || 0;
  const storageKey = "campus-food:cart:" + config.storeId;

  const $ = (id) => document.getElementById(id);
  const money = (n) => "NT$ " + n.toLocaleString("zh-TW");
  const normalizeNote = (text) => String(text || "").replace(/\s+/g, " ").trim();

  // 從其他頁按「上一頁」回來時，瀏覽器可能直接還原舊畫面；重新載入才會拿到最新菜單與訂單狀態
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) window.location.reload();
  });

  // ---------------------------------------------------------------
  // 儲存：sessionStorage 不能用（例如瀏覽器封鎖）時退回只存在這一頁
  // ---------------------------------------------------------------

  const storage = (() => {
    try {
      const probe = "__campus_food_probe__";
      window.sessionStorage.setItem(probe, probe);
      window.sessionStorage.removeItem(probe);
      return window.sessionStorage;
    } catch (error) {
      return null;
    }
  })();
  let memoryCopy = null;

  function readStored() {
    try {
      const data = JSON.parse(storage ? storage.getItem(storageKey) : memoryCopy);
      if (data && Array.isArray(data.lines)) return data;
    } catch (error) {
      // 內容壞掉就當成空的購物車
    }
    return { lines: [], baseline: null };
  }

  function save() {
    // baseline：購物車開始時，會員在這家店最新的訂單編號（訪客為 null）
    if (!cart.lines.length) cart.baseline = isMember ? lastOrderId : null;
    const text = JSON.stringify(cart);
    memoryCopy = text;
    if (storage) {
      try {
        storage.setItem(storageKey, text);
      } catch (error) {
        // 空間不足時只保留在這一頁
      }
    }
  }

  // 整理讀進來的購物車：移除售完、下架、格式不對的行，並套用上限
  function sanitize(data) {
    const lines = [];
    const totals = {};
    const soldOut = [];
    let removed = 0;

    for (const raw of data.lines) {
      const id = raw && String(raw.item_id);
      const item = items[id];
      const quantity = raw && Number(raw.quantity);
      if (!item || !Number.isInteger(quantity) || quantity < 1) {
        removed += 1;
        continue;
      }
      if (item.status !== "available") {
        soldOut.push(item.name);
        continue;
      }
      const note = normalizeNote(typeof raw.note === "string" ? raw.note : "").slice(0, limits.note);
      const allowed = Math.min(quantity, limits.itemQty - (totals[id] || 0));
      if (allowed <= 0) continue;
      const same = lines.find((line) => line.item_id === id && line.note === note);
      if (same) {
        same.quantity += allowed;
      } else if (lines.length < limits.lines) {
        lines.push({ item_id: id, quantity: allowed, note: note });
      } else {
        continue;
      }
      totals[id] = (totals[id] || 0) + allowed;
    }

    const messages = [];
    if (soldOut.length) messages.push(soldOut.join("、") + " 今日已售完，已從購物車移除");
    if (removed) messages.push("購物車中有 " + removed + " 項餐點已下架，已移除");
    return { cart: { lines: lines, baseline: data.baseline ?? null }, messages: messages };
  }

  const loaded = sanitize(readStored());
  const cart = loaded.cart;
  const startMessages = loaded.messages;

  if (isMember) {
    if (cart.lines.length && cart.baseline !== null && lastOrderId > cart.baseline) {
      cart.lines = [];
      startMessages.length = 0;
      startMessages.push("上一筆訂單已送出，購物車已清空");
    }
    if (!cart.lines.length || cart.baseline === null) cart.baseline = lastOrderId;
  }
  save();

  // ---------------------------------------------------------------
  // 提示訊息
  // ---------------------------------------------------------------

  const toastEl = $("cart-toast");
  let toastTimer = null;

  function toast(text, ms) {
    toastEl.textContent = text;
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms || 3000);
  }

  // ---------------------------------------------------------------
  // 購物車畫面
  // ---------------------------------------------------------------

  const linesEl = $("cart-lines");
  const checkoutForm = $("checkout-form");
  const checkoutButton = $("checkout-button");
  const loginLink = $("login-checkout");

  function itemTotal(id, exceptIndex) {
    return cart.lines.reduce(
      (sum, line, index) => (line.item_id === id && index !== exceptIndex ? sum + line.quantity : sum),
      0,
    );
  }

  function subtotal() {
    return cart.lines.reduce((sum, line) => sum + items[line.item_id].price * line.quantity, 0);
  }

  function isReady() {
    return canOrder && cart.lines.length > 0 && subtotal() >= config.minOrder;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function render() {
    linesEl.replaceChildren();
    let count = 0;
    cart.lines.forEach((line, index) => {
      const item = items[line.item_id];
      count += line.quantity;

      const li = el("li", "cart-line");
      const main = el("button", "cart-line-main");
      main.type = "button";
      main.disabled = !canOrder;
      main.title = canOrder ? "修改數量或備註" : "";
      const text = el("span", "cart-line-text");
      text.append(el("span", "cart-line-name", item.name + " × " + line.quantity));
      if (line.note) text.append(el("span", "cart-line-note", line.note));
      main.append(text, el("span", "cart-line-amount", money(item.price * line.quantity)));
      main.addEventListener("click", () => openEdit(index));

      const remove = el("button", "cart-line-remove", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "刪除 " + item.name);
      remove.addEventListener("click", () => removeLine(index));

      li.append(main, remove);
      linesEl.append(li);
    });

    const empty = cart.lines.length === 0;
    const total = subtotal();
    panel.classList.toggle("is-empty", empty);
    $("cart-empty").hidden = !empty;
    $("cart-summary").hidden = empty;
    $("cart-clear").hidden = empty;
    $("cart-count").textContent = count + " 件";
    $("cart-bar-total").textContent = money(total);
    $("cart-subtotal").textContent = money(total);

    const hint = $("cart-hint");
    const shortBy = config.minOrder - total;
    hint.hidden = empty || shortBy <= 0;
    hint.textContent = "還差 " + money(shortBy) + " 達到最低消費 " + money(config.minOrder);

    const ready = isReady();
    if (checkoutButton) checkoutButton.disabled = !ready;
    if (loginLink) {
      loginLink.classList.toggle("is-disabled", !ready);
      loginLink.setAttribute("aria-disabled", String(!ready));
    }

    // 菜單上顯示每個品項已點幾份
    document.querySelectorAll(".menu-item[data-item-id]").forEach((button) => {
      const badge = button.querySelector(".menu-item-count");
      if (!badge) return;
      const n = itemTotal(button.dataset.itemId, -1);
      badge.hidden = n === 0;
      badge.textContent = "已點 " + n;
    });
  }

  function removeLine(index) {
    const name = items[cart.lines[index].item_id].name;
    cart.lines.splice(index, 1);
    save();
    render();
    toast("已刪除 " + name);
  }

  // ---------------------------------------------------------------
  // 點餐小視窗
  // ---------------------------------------------------------------

  const dialog = $("item-dialog");
  const noteEl = $("item-note");
  const state = { id: null, editing: null, quantity: 1 };

  // 這一行最多能點幾份＝上限－購物車裡同品項其他行的數量
  function maxQuantity() {
    return limits.itemQty - itemTotal(state.id, state.editing === null ? -1 : state.editing);
  }

  function showMessage(text) {
    const message = $("dialog-message");
    message.textContent = text || "";
    message.hidden = !text;
  }

  function renderDialog() {
    const item = items[state.id];
    const max = maxQuantity();
    $("qty-value").textContent = state.quantity;
    $("qty-minus").disabled = state.quantity <= 1;
    $("qty-plus").disabled = state.quantity >= max;
    if (state.quantity >= max) {
      const others = limits.itemQty - max;
      showMessage("每項餐點最多 " + limits.itemQty + " 份" + (others ? "（購物車裡已有 " + others + " 份）" : ""));
    } else {
      showMessage("");
    }
    const action = state.editing === null ? "加入購物車" : "更新購物車";
    $("dialog-submit").textContent = action + "　" + money(item.price * state.quantity);
  }

  function openDialog(id, editing) {
    const item = items[id];
    state.id = id;
    state.editing = editing;
    const line = editing === null ? null : cart.lines[editing];
    state.quantity = line ? line.quantity : 1;
    noteEl.value = line ? line.note : "";
    $("note-count").textContent = noteEl.value.length;
    $("dialog-title").textContent = item.name;
    $("dialog-desc").textContent = item.description;
    $("dialog-desc").hidden = !item.description;
    $("dialog-price").textContent = money(item.price) + " / 份";
    $("dialog-remove").hidden = editing === null;
    renderDialog();
    dialog.showModal();
  }

  function openAdd(id) {
    const item = items[id];
    if (!item || !canOrder) return;
    if (itemTotal(id, -1) >= limits.itemQty) {
      toast(item.name + " 最多點 " + limits.itemQty + " 份");
      return;
    }
    openDialog(id, null);
  }

  function openEdit(index) {
    if (!canOrder) return;
    openDialog(cart.lines[index].item_id, index);
  }

  $("qty-minus").addEventListener("click", () => {
    if (state.quantity > 1) state.quantity -= 1;
    renderDialog();
  });
  $("qty-plus").addEventListener("click", () => {
    if (state.quantity < maxQuantity()) state.quantity += 1;
    renderDialog();
  });
  noteEl.addEventListener("input", () => {
    $("note-count").textContent = noteEl.value.length;
  });
  $("dialog-close").addEventListener("click", () => dialog.close());
  // 點小視窗外面的灰色區域也會關閉
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
  $("dialog-remove").addEventListener("click", () => {
    const index = state.editing;
    dialog.close();
    removeLine(index);
  });

  $("item-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const item = items[state.id];
    const note = normalizeNote(noteEl.value).slice(0, limits.note);
    const quantity = Math.min(state.quantity, maxQuantity());
    if (quantity < 1) return;

    // 同品項同備註的其他行：合併過去
    const same = cart.lines.findIndex(
      (line, index) => index !== state.editing && line.item_id === state.id && line.note === note,
    );

    if (state.editing === null) {
      if (same >= 0) {
        cart.lines[same].quantity += quantity;
      } else if (cart.lines.length >= limits.lines) {
        showMessage("購物車最多 " + limits.lines + " 項餐點，請先刪除部分餐點");
        return;
      } else {
        cart.lines.push({ item_id: state.id, quantity: quantity, note: note });
      }
      toast("已加入 " + item.name + " × " + quantity);
    } else {
      if (same >= 0) {
        cart.lines[same].quantity += quantity;
        cart.lines.splice(state.editing, 1);
      } else {
        cart.lines[state.editing].quantity = quantity;
        cart.lines[state.editing].note = note;
      }
      toast("已更新購物車");
    }
    save();
    render();
    dialog.close();
  });

  document.querySelectorAll(".menu-item[data-item-id]").forEach((button) => {
    button.addEventListener("click", () => openAdd(button.dataset.itemId));
  });

  // ---------------------------------------------------------------
  // 購物車按鈕
  // ---------------------------------------------------------------

  // 手機版：底部購物車條點一下展開明細
  $("cart-toggle").addEventListener("click", () => {
    const open = panel.classList.toggle("is-open");
    $("cart-toggle").setAttribute("aria-expanded", String(open));
  });

  $("cart-clear").addEventListener("click", () => {
    if (!window.confirm("確定要清空購物車嗎？")) return;
    cart.lines = [];
    save();
    render();
  });

  if (loginLink) {
    loginLink.addEventListener("click", (event) => {
      if (!isReady()) event.preventDefault();
    });
  }

  if (checkoutForm) {
    checkoutForm.addEventListener("submit", (event) => {
      if (!isReady()) {
        event.preventDefault();
        return;
      }
      const fields = $("checkout-fields");
      fields.replaceChildren();
      for (const line of cart.lines) {
        for (const [name, value] of [["item_id", line.item_id], ["quantity", line.quantity], ["note", line.note]]) {
          const input = document.createElement("input");
          input.type = "hidden";
          input.name = name;
          input.value = value;
          fields.append(input);
        }
      }
      checkoutButton.disabled = true;
      checkoutButton.textContent = "處理中…";
    });
  }

  render();
  if (startMessages.length) toast(startMessages.join("；"), 6000);
})();
