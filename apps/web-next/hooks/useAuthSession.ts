"use client";

import { useCallback, useEffect, useState } from "react";
import {
  CUSTOMER_TOKEN_STORAGE_KEY,
  CUSTOMER_SESSION_STORAGE_KEY,
  CUSTOMER_USER_STORAGE_KEY,
  logoutSession,
  getStoredUser,
  getToken,
  subscribeToAuthSessionChanges,
  restoreSession,
  type AuthUser
} from "@/lib/auth-client";

type AuthSession = {
  token: string | null;
  user: AuthUser | null;
  isAuthenticated: boolean;
  isReady: boolean;
};

function readCurrentSession() {
  const token = getToken();
  const user = getStoredUser();

  return {
    token,
    user: token && user ? user : null,
    isAuthenticated: Boolean(token && user)
  };
}

export function useAuthSession() {
  const [session, setSession] = useState<AuthSession>({
    token: null,
    user: null,
    isAuthenticated: false,
    isReady: false
  });

  const refreshSession = useCallback(() => {
    setSession({
      ...readCurrentSession(),
      isReady: true
    });
  }, []);

  const logout = useCallback(async () => {
    await logoutSession();
    refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    let active = true;
    void restoreSession().finally(() => {
      if (active) refreshSession();
    });

    const unsubscribe = subscribeToAuthSessionChanges(refreshSession);
    const handleStorage = (event: StorageEvent) => {
      if (
        event.key === CUSTOMER_TOKEN_STORAGE_KEY ||
        event.key === CUSTOMER_SESSION_STORAGE_KEY ||
        event.key === CUSTOMER_USER_STORAGE_KEY ||
        event.key === null
      ) {
        void restoreSession().finally(refreshSession);
      }
    };

    window.addEventListener("storage", handleStorage);

    return () => {
      active = false;
      unsubscribe();
      window.removeEventListener("storage", handleStorage);
    };
  }, [refreshSession]);

  return {
    ...session,
    logout
  };
}
