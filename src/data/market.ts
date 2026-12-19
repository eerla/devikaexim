interface Report {
  report_date: string;
  prices: { category: string; variety: string; min: number; max: number; note?: string }[];
  arrivals?: { new?: string; non_ac?: string; ac?: string };
  summary: string[];
  commentary?: string;
  comparison?: { previous_date: string; rows: ({previous_mid: number; mid: number; percent: number} | null)[] };
}

// Only the public, approved feed belongs in static HTML. Keep dev and offline builds usable.
async function snapshot(): Promise<Report | null> {
  if (!import.meta.env.PROD) return null;
  const origin = import.meta.env.PUBLIC_API_URL || 'https://devikaexim-market-api-980117553890.asia-south1.run.app';
  try {
    const response = await fetch(origin + '/api/prices/latest', {signal: AbortSignal.timeout(30000)});
    if (!response.ok) throw new Error('Price feed HTTP ' + response.status);
    const data: Report = await response.json();
    if (!data.report_date || !Array.isArray(data.summary) || !data.prices?.length ||
        !data.prices.every(p => p.variety && Number.isFinite(p.min) && p.min > 0 && Number.isFinite(p.max) && p.max >= p.min)) {
      throw new Error('Incomplete price feed');
    }
    return data;
  } catch (error) {
    console.warn('Price snapshot unavailable, using browser refresh', error);
    return null;
  }
}
export const report = await snapshot();
