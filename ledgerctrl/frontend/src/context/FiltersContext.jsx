import { createContext, useContext, useState, useCallback, useMemo, useRef, useEffect } from 'react'
import { todayStr, daysAgo } from '../lib/format'

const FiltersCtx = createContext(null)

export function FiltersProvider({ children }) {
  const [preset, setPreset] = useState('today')
  const [from, setFrom] = useState(todayStr())
  const [to, setTo] = useState(todayStr())
  const [company, setCompany] = useState('')
  const [branch, setBranch] = useState('')
  const [refreshTick, setRefreshTick] = useState(0)

  // Header "Synced …" state. Pages that call useSyncReporter() report when
  // their fetch really finishes; on other pages a refresh counts as synced
  // immediately (the old behaviour).
  const [lastSync, setLastSync] = useState(null)
  const [syncing, setSyncing] = useState(false)
  const [syncError, setSyncError] = useState(null)
  const reporters = useRef(0)
  const spinTimer = useRef(null)

  const applyPreset = useCallback((p) => {
    setPreset(p)
    const t = todayStr()
    if (p === 'today') { setFrom(t); setTo(t) }
    else if (p === '7d') { setFrom(daysAgo(6)); setTo(t) }
    else if (p === '30d') { setFrom(daysAgo(29)); setTo(t) }
    else if (p === '90d') { setFrom(daysAgo(89)); setTo(t) }
    // 'custom' leaves values untouched
  }, [])

  const setCustom = useCallback((f, t) => {
    setPreset('custom'); setFrom(f); setTo(t)
  }, [])

  const refresh = useCallback(() => {
    setRefreshTick(x => x + 1)
    setSyncing(true)
    clearTimeout(spinTimer.current)
    if (reporters.current === 0) {
      setLastSync(new Date())
      setSyncError(null)
      spinTimer.current = setTimeout(() => setSyncing(false), 800)
    }
  }, [])

  const markSynced = useCallback(() => {
    setLastSync(new Date()); setSyncing(false); setSyncError(null)
  }, [])
  const markSyncFailed = useCallback((e) => {
    setSyncing(false); setSyncError(e?.message || 'Refresh failed')
  }, [])
  const registerReporter = useCallback(() => {
    reporters.current += 1
    return () => { reporters.current -= 1 }
  }, [])

  useEffect(() => {
    // Child effects run first, so a reporting page has registered by now.
    if (reporters.current === 0) setLastSync(new Date())
    return () => clearTimeout(spinTimer.current)
  }, [])

  const value = useMemo(() => ({
    preset, from, to, company, branch, refreshTick,
    setPreset: applyPreset, setCustom, setCompany, setBranch, refresh,
    lastSync, syncing, syncError, markSynced, markSyncFailed, registerReporter,
  }), [preset, from, to, company, branch, refreshTick, applyPreset, setCustom, refresh,
    lastSync, syncing, syncError, markSynced, markSyncFailed, registerReporter])

  return <FiltersCtx.Provider value={value}>{children}</FiltersCtx.Provider>
}

export function useFilters() { return useContext(FiltersCtx) }

/** For pages whose loads drive the header's "Synced …": call markSynced()
 *  after a successful fetch and markSyncFailed(error) after a failed one. */
export function useSyncReporter() {
  const { registerReporter, markSynced, markSyncFailed } = useContext(FiltersCtx)
  useEffect(() => registerReporter(), [registerReporter])
  return { markSynced, markSyncFailed }
}
