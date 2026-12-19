import {label, matching, marketStatus, range, rupees, varieties, type Sheet, type Rate} from '../data/rates';

const root = document.querySelector<HTMLElement>('[data-rate-tools]')!;
const slug = root.dataset.slug || '';
const mode = root.dataset.mode;
const api = document.getElementById('api-url')!.textContent!.trim();
const status = root.querySelector<HTMLElement>('.rate-status')!;
const selector = root.querySelector<HTMLSelectElement>('[data-rate]');
const weight = root.querySelector<HTMLInputElement>('[data-weight]');
const weightUnit = root.querySelector<HTMLSelectElement>('[data-weight-unit]');
let sheet: Sheet | null = JSON.parse(root.dataset.sheet || 'null');
let unit = 'quintal';
const preference = 'devikaexim:price-unit';
try { if (localStorage.getItem(preference) === 'kg') unit = 'kg'; } catch {}
const fallback = new Map<string,Sheet | null>();
let offline = false;

function estimate() {
  if (!selector || !weight || !weightUnit) return;
  const link = root.querySelector<HTMLAnchorElement>('[data-estimate-link]')!;
  const output = root.querySelector('output')!;
  const rate = sheet?.prices[selector.selectedIndex];
  const kg = weight.valueAsNumber * Number(weightUnit.value);
  link.hidden = true;
  if (!rate || !sheet) { output.value = 'No matching rate available.'; return; }
  if (!Number.isFinite(kg) || kg <= 0 || !weight.validity.valid) {
    output.value = 'Enter a quantity from 0.01 to 10,00,000.'; return;
  }
  output.value = range(rate,kg/100) + ' for ' + kg.toLocaleString('en-IN') + ' kg';
  link.href = 'https://wa.me/918341339975?text=' + encodeURIComponent(
    'Please quote for ' + kg.toLocaleString('en-IN') + ' kg of ' + label(rate) + '. Market report ' + sheet.report_date + '. Delivery location: ');
  link.hidden = false;
}

function gradeList(el:HTMLElement, rates:Rate[], date:string) {
  el.replaceChildren();
  if (!rates.length) el.textContent = 'No matching rate in this report.';
  for (const rate of rates) {
    const row = document.createElement('div');
    const title = document.createElement('span');
    const amount = document.createElement('b');
    title.textContent = label(rate);
    amount.textContent = range(rate, unit === 'kg' ? 0.01 : 1) + ' / ' + unit;
    row.append(title,amount);
    el.append(row);
  }
  if (date) el.prepend('Last reported ' + date + ' · historical rates');
}

async function previous(key:string, date:string) {
  if (fallback.has(key)) return;
  fallback.set(key,null);
  try {
    const response = await fetch(api + '/api/prices/history?days=1825&variety=' + encodeURIComponent(varieties[key][1]));
    if (!response.ok) return;
    const rows: {date:string;variety:string;grade:string;min_price:number;max_price:number}[] = (await response.json()).data;
    const earlier = rows.filter(r=>r.date < date && r.min_price > 0 && r.max_price >= r.min_price);
    const last = earlier.map(r=>r.date).sort().pop();
    if (!last) return;
    fallback.set(key,{report_date:last,prices:earlier.filter(r=>r.date===last).map(r=>({
      variety:r.variety, category:r.grade, min:r.min_price, max:r.max_price
    }))});
    render();
  } catch { /* Leave unavailable varieties unpriced. */ }
}

function updateStatus() {
  if (!sheet) return;
  status.textContent = (offline ? 'Saved report · ' : '') + marketStatus(sheet.report_date) +
    ' · Report ' + sheet.report_date + ' IST';
}

function render() {
  root.querySelectorAll<HTMLButtonElement>('[data-unit]').forEach(b=>b.setAttribute('aria-pressed',String(unit===b.dataset.unit)));
  if (!sheet) {
    if (offline) status.textContent = 'Market rates are temporarily unavailable.';
    return;
  }
  const archive = slug && !sheet.prices.length ? fallback.get(slug) : null;
  updateStatus();
  if (mode === 'report') {
    const factor = unit === 'kg' ? 0.01 : 1;
    document.getElementById('reportUnit')!.textContent = unit;
    document.querySelectorAll('#pricesTableBody tr').forEach((tr,i)=>{
      const row = sheet?.prices[i];
      if (!row) return;
      tr.querySelectorAll('td.price').forEach((cell,j)=>cell.textContent=rupees((j ? row.max : row.min)*factor));
      const movement = tr.querySelector<HTMLElement>('.mid-change small');
      if (movement) movement.textContent = rupees(Number(movement.dataset.before)*factor) + ' → ' + rupees(Number(movement.dataset.after)*factor);
    });
  }
  if (slug) {
    if (!sheet.prices.length && !offline) void previous(slug,sheet.report_date);
    gradeList(root.querySelector('.grade-list')!,archive?.prices || sheet.prices,archive?.report_date || '');
  }
  if (selector) {
    const selected = selector.selectedOptions[0]?.dataset.label;
    selector.replaceChildren();
    for (const rate of sheet.prices) {
      const option = new Option(label(rate) + ' · ' + range(rate,unit==='kg'?0.01:1) + ' / ' + unit);
      option.dataset.label = label(rate);
      selector.add(option);
    }
    const ix = sheet.prices.findIndex(r=>label(r)===(selected || 'AC · TEJA'));
    if (ix>=0) selector.selectedIndex=ix;
    selector.disabled = !sheet.prices.length;
    root.querySelector('details')!.hidden = selector.disabled;
    estimate();
  }
  if (mode==='compare') {
    for (const el of document.querySelectorAll<HTMLElement>('[data-comparison]:not([hidden]) [data-grade]')) {
      const key = el.dataset.grade!;
      const rows = matching(sheet.prices,key);
      const older = !rows.length ? fallback.get(key) : null;
      if (!rows.length && !offline) void previous(key,sheet.report_date);
      gradeList(el,older?.prices || rows,older?.report_date || '');
    }
  }
}

function accept(data:Sheet) {
  if (!data?.report_date || !Array.isArray(data.prices) || !data.prices.length) return;
  sheet = {report_date:data.report_date,prices:matching(data.prices,slug)};
  offline = false;
  render();
}
root.querySelectorAll<HTMLButtonElement>('[data-unit]').forEach(b=>b.addEventListener('click',()=>{
  unit=b.dataset.unit!;
  try {localStorage.setItem(preference,unit);} catch {}
  render();
}));
root.addEventListener('input',estimate);
if (mode==='compare') {
  const boxes = Array.from(document.querySelectorAll<HTMLInputElement>('[data-choice]'));
  const first = new URLSearchParams(location.search).get('first');
  if (boxes.some(b=>b.value===first)) {
    const keys = [...new Set([first,'teja','334-sannam','byadgi'])].slice(0,3);
    boxes.forEach(b=>b.checked=keys.includes(b.value));
  }
  function compare(){
    const keys=boxes.filter(b=>b.checked).map(b=>b.value);
    for (const b of boxes) {
      b.disabled = b.checked ? keys.length===1 : keys.length===3;
      document.getElementById('compare-'+b.value)!.hidden=!b.checked;
    }
    document.getElementById('selection-count')!.textContent=keys.length+' of 3 selected';
    render();
  }
  boxes.forEach(b=>b.addEventListener('change',compare));
  compare();
}
render();
if (mode==='report') {
  const table=document.getElementById('market-section') as HTMLElement & {latest?:Sheet; failed?:boolean};
  const update = () => {
    if (table.latest && !table.failed) accept(table.latest);
    else if (table.failed) { offline = true; render(); }
  };
  table.addEventListener('market-update',update);
  update();
} else {
  fetch(api+'/api/prices/latest').then(r=>{if(!r.ok)throw Error();return r.json()})
    .then(accept).catch(()=>{offline=true;render()});
}
document.addEventListener('visibilitychange', updateStatus);
setInterval(() => { if (!document.hidden) updateStatus(); }, 60000);
