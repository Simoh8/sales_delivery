// A run's stops on a small map: numbered markers in stop order joined by a
// thin line, plus the store if one is set. Stops without valid coordinates
// are left off (the stop list says "not on map").
import { useEffect, useRef } from 'react'
import L from 'leaflet'
import { isValidLatLng, applyDefaultView, loadMapDefaults, defaultCenter, storeLocation } from '../../lib/geo'

const pinIcon = (n, tone) => L.divIcon({
  className: '',
  html: `<div style="background:${tone};color:#fff;width:22px;height:22px;border-radius:9999px;border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;font:600 11px/1 system-ui">${n}</div>`,
  iconSize: [22, 22],
  iconAnchor: [11, 11],
})

// Tooltips are HTML: escape customer names.
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])

const DONE = new Set(['Delivered', 'Partially Delivered'])
const BAD = new Set(['Failed', 'Returned', 'Cancelled'])

export default function RunMap({ stops, height = 'h-64' }) {
  const ref = useRef(null)
  const mapRef = useRef(null)
  const layerRef = useRef(null)

  useEffect(() => {
    if (!ref.current || mapRef.current) return
    const { center, zoom } = defaultCenter()
    const map = L.map(ref.current, { zoomControl: true, attributionControl: false }).setView(center, zoom)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19 }).addTo(map)
    mapRef.current = map
    layerRef.current = L.layerGroup().addTo(map)
    setTimeout(() => map.invalidateSize(), 50)
    return () => { map.remove(); mapRef.current = null }
  }, [])

  useEffect(() => {
    let cancelled = false
    loadMapDefaults().finally(() => {
      const map = mapRef.current
      if (cancelled || !map) return
      const layer = layerRef.current
      layer.clearLayers()
      const pts = []
      ;(stops || []).forEach((s, i) => {
        if (!isValidLatLng(s.latitude, s.longitude)) return
        const p = [Number(s.latitude), Number(s.longitude)]
        pts.push(p)
        const tone = DONE.has(s.status) ? '#10b981' : BAD.has(s.status) ? '#f43f5e' : '#0f172a'
        L.marker(p, { icon: pinIcon(s.stop_sequence || i + 1, tone) })
          .bindTooltip(`${s.stop_sequence || i + 1}. ${esc(s.customer_name || s.customer || s.name)}`)
          .addTo(layer)
      })
      if (pts.length > 1) L.polyline(pts, { color: '#0ea5e9', weight: 2, opacity: 0.7, dashArray: '4 4' }).addTo(layer)
      const store = storeLocation()
      if (store) {
        L.circleMarker(store, { radius: 5, color: '#fff', weight: 2, fillColor: '#6366f1', fillOpacity: 1 })
          .bindTooltip('Store').addTo(layer)
      }
      applyDefaultView(map, pts, { pad: 0.2 })
    })
    return () => { cancelled = true }
  }, [stops])

  const missing = (stops || []).filter(s => !isValidLatLng(s.latitude, s.longitude)).length
  return (
    <div>
      <div ref={ref} className={`${height} w-full rounded-lg border border-slate-200`} />
      {missing > 0 && (
        <div className="mt-1 text-[11px] text-slate-400">{missing} stop(s) have no coordinates and aren't on the map.</div>
      )}
    </div>
  )
}
