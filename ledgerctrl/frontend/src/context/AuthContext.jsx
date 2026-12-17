import { createContext, useContext, useState, useCallback, useEffect, useRef } from 'react'
import { services } from '../lib/services'
import { getStoredUser, setSession, clearSession, getRefreshToken, getAccessToken } from '../lib/api'

// What the session user may do comes from the server (ledgerctrl/roles.py
// capabilities); the UI never tests role names.
function userFrom(data, fallbackEmail) {
  return {
    email: data.email || fallbackEmail,
    full_name: data.full_name || fallbackEmail,
    roles: data.roles || [],
    role_labels: data.role_labels || [],
    capabilities: data.capabilities || [],
  }
}

const AuthCtx = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(getStoredUser)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [sessionChecked, setSessionChecked] = useState(false)
  const ssoTried = useRef(false)

  // SSO: if the browser already has an authenticated Frappe session (e.g. the
  // user is logged into the desk), exchange it for JWT tokens and skip the
  // password prompt. Runs once per page load; explicit logout won't re-trigger.
  useEffect(() => {
    if (ssoTried.current) return
    ssoTried.current = true
    if (getStoredUser()) {
      setSessionChecked(true)
      return
    }
    ;(async () => {
      try {
        const res = await services.sessionLogin()
        const data = res?.data || res
        if (data?.access_token) {
          const u = userFrom(data)
          setSession(data, u)
          setUser(u)
        }
      } catch { /* no desk session -> show login form */ }
      finally { setSessionChecked(true) }
    })()
  }, [])

  const login = useCallback(async (usr, passwd) => {
    setLoading(true); setError(null)
    try {
      const res = await services.login(usr, passwd)
      const data = res?.data || res
      if (!data?.access_token) throw new Error(res?.message || 'Login failed')
      const u = userFrom(data, usr)
      setSession(data, u)
      setUser(u)
      return true
    } catch (e) {
      setError(e.message)
      return false
    } finally { setLoading(false) }
  }, [])

  const logout = useCallback(async () => {
    try { await services.logout(getRefreshToken()) } catch { /* ignore */ }
    clearSession()
    setUser(null)
  }, [])

  // Refresh roles and capabilities from the server once signed in, so a role
  // change (or a session stored before capabilities existed) applies at once.
  const email = user?.email
  useEffect(() => {
    if (!email || !getAccessToken()) return
    services.sessionContext()
      .then(ctx => {
        if (!ctx?.capabilities) return
        setUser(prev => {
          const next = { ...prev, ...ctx, email: prev?.email || ctx.user }
          setSession({ access_token: getAccessToken(), refresh_token: getRefreshToken() }, next)
          return next
        })
      })
      .catch(() => { /* keep what we have; the server still enforces access */ })
  }, [email])

  // can('dispatch') etc.: see ledgerctrl/roles.py for the capability names.
  const can = useCallback((...caps) => caps.some(c => user?.capabilities?.includes(c)), [user])

  return (
    <AuthCtx.Provider value={{ user, loading, error, login, logout, can, isAuthed: !!user?.email, sessionChecked }}>
      {sessionChecked ? children : null}
    </AuthCtx.Provider>
  )
}

export function useAuth() { return useContext(AuthCtx) }
