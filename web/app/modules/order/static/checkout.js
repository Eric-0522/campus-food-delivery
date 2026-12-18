const coupon = document.getElementById("order-coupon");
const discount = document.getElementById("order-discount");
const total = document.getElementById("order-total");

function updateTotal() {
    const amount = Number(coupon.selectedOptions[0].dataset.discount);
    discount.textContent = "− NT$ " + amount.toLocaleString("zh-TW");
    total.textContent = "NT$ " + (Number(total.dataset.base) - amount).toLocaleString("zh-TW");
}

coupon.addEventListener("change", updateTotal);
updateTotal();
