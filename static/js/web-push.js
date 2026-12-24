const pushForm = document.getElementById("web-push-form");

if (window.isSecureContext && "serviceWorker" in navigator && "PushManager" in window
    && "Notification" in window) {
  pushForm.hidden = false;
  pushForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = pushForm.querySelector("button");
    const status = pushForm.querySelector("[role=status]");
    button.disabled = true;
    try {
      if (await Notification.requestPermission() !== "granted") {
        status.textContent = "مرورگر اجازهٔ نمایش اعلان را نداد.";
        return;
      }
      await navigator.serviceWorker.register(pushForm.dataset.worker);
      const registration = await navigator.serviceWorker.ready;
      const options = {userVisibleOnly: true, applicationServerKey: pushForm.dataset.publicKey};
      let subscription = await registration.pushManager.getSubscription();
      subscription ??= await registration.pushManager.subscribe(options);

      async function save(current) {
        const {endpoint, keys} = current.toJSON();
        const formData = new FormData(pushForm);
        formData.set("endpoint", endpoint);
        formData.set("p256dh", keys.p256dh);
        formData.set("auth", keys.auth);
        return fetch(pushForm.action, {method: "POST", body: formData, redirect: "error"});
      }

      let response = await save(subscription);
      if (response.status === 409) {
        await subscription.unsubscribe();
        subscription = await registration.pushManager.subscribe(options);
        response = await save(subscription);
      }
      if (!response.ok) throw new Error();
      status.textContent = "اعلان برای این حساب در این مرورگر فعال شد.";
    } catch {
      status.textContent = "فعال‌سازی اعلان ممکن نشد. پیام‌ها در برنامه در دسترس‌اند.";
    } finally {
      button.disabled = false;
    }
  });
}
