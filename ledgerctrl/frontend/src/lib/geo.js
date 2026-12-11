// Shared map helpers: which coordinates are drawable, and where a map opens.
import L from 'leaflet'
import { services } from './services'

// Used until /get_map_defaults answers, and when it has no store location.
export const NAIROBI = { lat: -1.2921, lng: 36.8219, zoom: 12 }

let defaults = { store: null, fallback: NAIROBI }
let defaultsPromise = null

/** Fetch the store location once (Delivery Settings); safe to call often. */
export function loadMapDefaults() {
  if (!defaultsPromise) {
    defaultsPromise = services.mapDefaults()
      .then(res => { defaults = { store: res?.store || null, fallback: res?.fallback || NAIROBI } })
      .catch(() => { defaultsPromise = null }) // retry on the next map
  }
  return defaultsPromise
}

/** Forget the cached store location (after Delivery Settings change). */
export function resetMapDefaults() {
  defaults = { store: null, fallback: NAIROBI }
  defaultsPromise = null
  return loadMapDefaults()
}

/** Numeric, within range, and not the 0,0 placeholder used by test data. */
export function isValidLatLng(lat, lng) {
  if (lat === null || lat === undefined || lng === null || lng === undefined || lat === '' || lng === '') return false
  const a = Number(lat), b = Number(lng)
  if (!Number.isFinite(a) || !Number.isFinite(b)) return false
  if (a < -90 || a > 90 || b < -180 || b > 180) return false
  return !(Math.abs(a) < 1e-6 && Math.abs(b) < 1e-6)
}

/** Items whose coordinates are drawable. */
export function withValidLatLng(items, latKey = 'latitude', lngKey = 'longitude') {
  return (items || []).filter(i => i && isValidLatLng(i[latKey], i[lngKey]))
}

/** [[lat, lng], ...] keeping only drawable points. */
export function validPoints(points) {
  return (points || []).filter(p => p && isValidLatLng(p[0], p[1])).map(p => [Number(p[0]), Number(p[1])])
}

/** The store's [lat, lng] from Delivery Settings, or null if not set. */
export function storeLocation() {
  const s = defaults.store
  return s && isValidLatLng(s.lat, s.lng) ? [Number(s.lat), Number(s.lng)] : null
}

/** The store (if configured) or Nairobi, as {center, zoom}. */
export function defaultCenter() {
  const s = defaults.store
  const c = s && isValidLatLng(s.lat, s.lng) ? s : (defaults.fallback || NAIROBI)
  return { center: [Number(c.lat), Number(c.lng)], zoom: NAIROBI.zoom }
}

/**
 * Fit the map to the valid points, or centre on the store / Nairobi.
 * Returns true when it fitted real points.
 */
export function applyDefaultView(map, points, { pad = 0.15, maxZoom = 16, animate = false } = {}) {
  if (!map) return false
  const pts = validPoints(points)
  if (pts.length === 1) {
    map.setView(pts[0], 14, { animate })
    return true
  }
  if (pts.length > 1) {
    const bounds = L.latLngBounds(pts).pad(pad)
    if (animate) map.flyToBounds(bounds, { maxZoom, duration: 0.6 })
    else map.fitBounds(bounds, { maxZoom })
    return true
  }
  const { center, zoom } = defaultCenter()
  map.setView(center, zoom, { animate })
  return false
}
