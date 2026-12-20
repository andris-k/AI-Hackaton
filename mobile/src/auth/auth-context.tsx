/**
 * Who is signed in on this phone. The key is kept in the device's secure
 * storage (Keychain / Keystore), never in plain storage.
 */
import * as SecureStore from 'expo-secure-store';
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { apiFor, request, signIn as apiSignIn, type Api, type Me } from '@/api/client';

const STORAGE_KEY = 'fixed-assets-inventory.connection';

export type Connection = {
  apiUrl: string;
  key: string;
  /** The signed-in user; null when connected with an administrator's API key. */
  userEmail: string | null;
  deviceName: string;
  organization: string;
};

type AuthState = {
  loading: boolean;
  connection: Connection | null;
  api: Api | null;
  signIn: (apiUrl: string, email: string, password: string, deviceName: string) => Promise<void>;
  /** Connect with a key from the QR code on the API keys page. */
  connectWithKey: (apiUrl: string, key: string) => Promise<void>;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [connection, setConnection] = useState<Connection | null>(null);

  useEffect(() => {
    SecureStore.getItemAsync(STORAGE_KEY)
      .then((saved) => setConnection(saved ? (JSON.parse(saved) as Connection) : null))
      .catch(() => setConnection(null))
      .finally(() => setLoading(false));
  }, []);

  const save = useCallback(async (next: Connection | null) => {
    if (next) await SecureStore.setItemAsync(STORAGE_KEY, JSON.stringify(next));
    else await SecureStore.deleteItemAsync(STORAGE_KEY);
    setConnection(next);
  }, []);

  const signIn = useCallback(
    async (apiUrl: string, email: string, password: string, deviceName: string) => {
      const result = await apiSignIn(apiUrl, email, password, deviceName);
      await save({
        apiUrl,
        key: result.key,
        userEmail: result.user_email,
        deviceName,
        organization: result.organization,
      });
    },
    [save],
  );

  const connectWithKey = useCallback(
    async (apiUrl: string, key: string) => {
      const me = await request<Me>(apiUrl, key, 'GET', '/me');
      await save({ apiUrl, key, userEmail: me.user_email ?? null, deviceName: me.key_name, organization: me.organization });
    },
    [save],
  );

  const signOut = useCallback(async () => {
    if (connection?.userEmail) {
      // Revoke the device sign-in; forget it locally even when offline.
      await apiFor(connection.apiUrl, connection.key).signOut().catch(() => undefined);
    }
    await save(null);
  }, [connection, save]);

  const value = useMemo<AuthState>(
    () => ({
      loading,
      connection,
      api: connection ? apiFor(connection.apiUrl, connection.key) : null,
      signIn,
      connectWithKey,
      signOut,
    }),
    [loading, connection, signIn, connectWithKey, signOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const state = useContext(AuthContext);
  if (!state) throw new Error('useAuth must be used inside AuthProvider');
  return state;
}

/** The API of the signed-in phone, for screens behind the sign-in. */
export function useApi(): Api {
  const { api } = useAuth();
  if (!api) throw new Error('Not signed in');
  return api;
}
