// Use the existing GTM Google tag. Do not configure another page view.
function send(command: 'event', name: 'generate_lead' | 'whatsapp_click',
              params: { send_to: string; contact_method: string }) {
  const site = window as Window & { dataLayer?: unknown[] };
  // Google's command queue expects the gtag arguments object.
  site.dataLayer?.push(arguments);
}

export function trackContact(method: 'form' | 'whatsapp') {
  if (location.origin !== 'https://devikaexim.in' || location.pathname.startsWith('/admin-parser')) return;
  try {
    send('event', method === 'form' ? 'generate_lead' : 'whatsapp_click', {
      send_to: 'G-LWBR314X2N',
      contact_method: method
    });
  } catch {
    // Blocking analytics must never affect navigation or a successful enquiry.
  }
}
