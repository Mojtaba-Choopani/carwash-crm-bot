async function authorizedDestination(delivery) {
  if (typeof delivery !== "string" || !/^[1-9][0-9]{0,18}$/.test(delivery)) return null;
  try {
    const response = await fetch(`/customer/push/deliveries/${delivery}/`, {
      credentials: "same-origin", cache: "no-store", redirect: "error",
    });
    if (!response.ok) return null;
    const {url} = await response.json();
    return /^\/customer\/messages\/promotions\/[0-9a-f-]{36}\/$/.test(url) ? url : null;
  } catch {
    return null;
  }
}

self.addEventListener("push", (event) => {
  event.waitUntil((async () => {
    let delivery;
    try {
      delivery = event.data.json().delivery;
    } catch {
      return;
    }
    if (await authorizedDestination(delivery)) {
      await self.registration.showNotification("اپ‌کار", {
        body: "پیام جدیدی در برنامه دارید.",
        tag: `delivery-${delivery}`,
        data: {delivery},
      });
    }
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const destination = await authorizedDestination(event.notification.data?.delivery);
    if (destination) await self.clients.openWindow(destination);
  })());
});
