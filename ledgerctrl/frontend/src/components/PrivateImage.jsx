import { useEffect, useState } from 'react'
import { API_BASE, getAccessToken } from '../lib/api'
import { Modal } from './ui'

// Private files (/private/files/...) need the Bearer token, which a plain
// <img src> can't send. Fetch with the token and show a blob URL instead.
// The server decides who may see the file (uploader or anyone who can read
// the Delivery Job).
function usePrivateBlob(url) {
  const [state, setState] = useState({ src: null, error: null })
  useEffect(() => {
    if (!url) return undefined
    let objectUrl = null
    let cancelled = false
    const headers = {}
    const token = getAccessToken()
    if (token) headers.Authorization = `Bearer ${token}`
    fetch(`${API_BASE}${url}`, { headers, credentials: 'same-origin' })
      .then(r => { if (!r.ok) throw new Error(r.status === 403 ? 'No access' : `HTTP ${r.status}`); return r.blob() })
      .then(b => {
        if (cancelled) return
        objectUrl = URL.createObjectURL(b)
        setState({ src: objectUrl, error: null })
      })
      .catch(e => { if (!cancelled) setState({ src: null, error: e.message }) })
    return () => { cancelled = true; if (objectUrl) URL.revokeObjectURL(objectUrl) }
  }, [url])
  return state
}

export default function PrivateImage({ url, alt = '', className = '', zoomable = true, title }) {
  const { src, error } = usePrivateBlob(url)
  const [open, setOpen] = useState(false)
  if (!url) return null
  if (error) {
    return (
      <div className={`flex items-center justify-center rounded border border-dashed border-slate-300 bg-slate-50 text-[10px] text-slate-400 ${className}`}>
        {error}
      </div>
    )
  }
  if (!src) return <div className={`animate-pulse rounded bg-slate-100 ${className}`} />
  return (
    <>
      <img
        src={src} alt={alt} title={title || alt}
        onClick={zoomable ? () => setOpen(true) : undefined}
        className={`${className} ${zoomable ? 'cursor-zoom-in' : ''}`}
      />
      {open && (
        <Modal open onClose={() => setOpen(false)} title={title || alt || 'Image'} width="max-w-4xl">
          <div className="flex justify-center bg-slate-900 p-3">
            <img src={src} alt={alt} className="max-h-[75vh] max-w-full object-contain" />
          </div>
        </Modal>
      )}
    </>
  )
}
