"use client";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, ApiUnreachableError, tokenStore, type User } from "./api";

interface AuthState {
  user: User | null;
  status: "loading" | "authed" | "anon" | "offline";
  setSession: (token: string, user: User) => void;
  logout: () => void;
  refresh: () => Promise<void>;
}
const Ctx = createContext<AuthState>({ user: null, status: "loading", setSession: () => {}, logout: () => {}, refresh: async () => {} });

const USER_KEY = "tw.user";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthState["status"]>("loading");

  const refresh = useCallback(async () => {
    if (!tokenStore.get()) { setUser(null); setStatus("anon"); return; }
    try {
      const me = await api.auth.me();
      setUser(me); setStatus("authed");
      try { localStorage.setItem(USER_KEY, JSON.stringify(me)); } catch { /* ignore */ }
    } catch (e) {
      if (e instanceof ApiUnreachableError) {
        // Keep the session; show cached profile and an offline banner rather than logging out.
        try { const c = localStorage.getItem(USER_KEY); if (c) setUser(JSON.parse(c)); } catch { /* ignore */ }
        setStatus("offline");
      } else { tokenStore.set(null); setUser(null); setStatus("anon"); }
    }
  }, []);

  useEffect(() => {
    refresh();
    const onUnauth = () => { setUser(null); setStatus("anon"); };
    window.addEventListener("tw:unauthorized", onUnauth);
    return () => window.removeEventListener("tw:unauthorized", onUnauth);
  }, [refresh]);

  const setSession = useCallback((token: string, u: User) => {
    tokenStore.set(token); setUser(u); setStatus("authed");
    try { localStorage.setItem(USER_KEY, JSON.stringify(u)); } catch { /* ignore */ }
  }, []);
  const logout = useCallback(() => {
    tokenStore.set(null); setUser(null); setStatus("anon");
    try { localStorage.removeItem(USER_KEY); } catch { /* ignore */ }
  }, []);

  return <Ctx.Provider value={{ user, status, setSession, logout, refresh }}>{children}</Ctx.Provider>;
}
export const useAuth = () => useContext(Ctx);
