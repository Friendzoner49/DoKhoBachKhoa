// Reads the already-published public price list -- the bot never
// touches the shop's real database (see CLAUDE.md section 6: bot <->
// app data contract). Dishes the owner reopened from the phone (adminReopen.js) are laid over it
// until the app has booked them and the site was published again.
import { applyOverrides, effectiveOverrides } from "./adminReopen.js";

export async function fetchCatalogFull(env) {
  const res = await fetch(env.CATALOG_URL, {
    cf: { cacheTtl: 300, cacheEverything: true },
  });
  if (!res.ok) {
    throw new Error(`Catalog fetch failed: HTTP ${res.status}`);
  }
  const data = await res.json();
  let overrides = {};
  try {
    overrides = await effectiveOverrides(env, Date.parse(data.updated_at));
  } catch (err) {
    console.error("reopen overrides unreadable:", err);
  }
  return { items: applyOverrides(data.items || [], overrides), overrides };
}

export async function fetchCatalog(env) {
  return (await fetchCatalogFull(env)).items;
}

export function findByCode(items, code) {
  return items.find((i) => i.code === code);
}
