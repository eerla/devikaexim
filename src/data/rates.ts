export type Rate = {variety:string; category:string; min:number; max:number; note?:string};
export type Sheet = {report_date:string; prices:Rate[]};

// Match the start of a variety, never a substring such as GANESH ARMOUR.
export const varieties: Record<string, [string,string,RegExp]> = {
  teja: ['Teja S17','Teja',/^TEJA\b/i],
  '334-sannam': ['334 Sannam','334/Sannam',/^(334|SANNAM|S10)\b/i],
  byadgi: ['Byadgi','Byadgi',/^(355\s+)?BYA?DGI\b/i],
  '341': ['Guntur 341','341',/^341\b/],
  no5: ['No. 5','NO 5',/^NO\.?\s*5\b/i],
  armoor: ['Armoor','Armoor',/^ARM(OOR|OUR)\b/i],
  dd: ['Devanur Deluxe','DD',/^(DD|DEVANUR DELUXE)\b/i]
};

export const rupees = (n:number) => '₹' + n.toLocaleString('en-IN',{maximumFractionDigits:3});
export const range = (r:Rate, factor:number) => rupees(r.min * factor) +
  (r.max === r.min ? '' : ' – ' + rupees(r.max * factor));
export const label = (r:Rate) => [r.category, r.variety, r.note].filter(Boolean).join(' · ');
export const matching = (prices:Rate[],slug:string) =>
  slug ? prices.filter(p => varieties[slug]?.[2].test(p.variety.trim())) : prices;

export function marketStatus(date:string, now = new Date()) {
  const today = new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kolkata'}).format(now);
  const day = new Date(today + 'T00:00:00Z').getUTCDay();
  if (day === 6 || day === 0) return 'Weekend · market closed';
  if (date === today) return 'Today’s report available';
  const gap = (Date.parse(today) - Date.parse(date)) / 86400000;
  return gap > (day === 1 ? 3 : 1) ? 'Older report · check availability' : 'Awaiting today’s report';
}
