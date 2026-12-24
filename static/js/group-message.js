const messageBox = document.getElementById("id_body");
const counter = document.getElementById("message-counter");
const boundaryWhitespace = /^[\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]+|[\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]+$/gu;

function updateCounter() {
  const length = Array.from(messageBox.value.replace(boundaryWhitespace, "")).length;
  counter.textContent = `${length.toLocaleString("fa-IR")} کاراکتر`;
  messageBox.setCustomValidity(length > 2000 ? "حداکثر ۲۰۰۰ نویسه وارد کنید." : "");
}

messageBox.addEventListener("input", updateCounter);
updateCounter();
