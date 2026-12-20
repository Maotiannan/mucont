"use client";

import { createContext, useContext, useMemo } from "react";
import type { ReactNode } from "react";

type AuthSessionContextValue = {
  signOut: () => Promise<void>;
};

const AuthSessionContext = createContext<AuthSessionContextValue | null>(null);
const AuthSessionSuspendedContext = createContext(false);

export function AuthSessionProvider({
  children,
  signOut,
  suspended = false,
}: {
  children: ReactNode;
  signOut: () => Promise<void>;
  suspended?: boolean;
}) {
  const value = useMemo(() => ({ signOut }), [signOut]);
  return <AuthSessionContext.Provider value={value}>
    <AuthSessionSuspendedContext.Provider value={suspended}>{children}</AuthSessionSuspendedContext.Provider>
  </AuthSessionContext.Provider>;
}

/** Portals retain React context even outside the hidden workspace DOM. */
export function useAuthSessionSuspended(): boolean {
  return useContext(AuthSessionSuspendedContext);
}

export function useAuthSession(): AuthSessionContextValue {
  const context = useContext(AuthSessionContext);
  if (!context) {
    throw new Error("useAuthSession must be used inside AuthSessionProvider");
  }
  return context;
}
