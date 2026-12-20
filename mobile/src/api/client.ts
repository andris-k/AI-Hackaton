/**
 * Calls to the Fixed assets inventory API (/api/v1).
 *
 * Every change is sent with an Idempotency-Key, and resent with the same key
 * when the connection drops: the server then answers the first result again
 * instead of counting an asset twice.
 */
import * as Crypto from 'expo-crypto';

import type { components } from './schema';

export type Schemas = components['schemas'];
export type InventorySession = Schemas['InventorySession'];
export type SessionAsset = Schemas['SessionAsset'];
export type CountResult = Schemas['CountResult'];
export type Location = Schemas['Location'];
export type UnknownCode = Schemas['UnknownCode'];
export type SignInResult = Schemas['SignInResult'];
export type Me = Schemas['Me'];
/** `not_found` defaults to false on the server. */
export type CountIn = Omit<Schemas['CountIn'], 'not_found'> & { not_found?: boolean };

/** An error answer from the API, or `offline` (status 0) when it couldn't be reached. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: { field?: string; message?: string; existing_id?: string }[] = [],
  ) {
    super(message);
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
const RETRIES = 2;
const TIMEOUT_MS = 15_000;

/** "https://assets.example.com/" -> "https://assets.example.com/api/v1". */
export function apiUrlFrom(address: string): string {
  let url = address.trim().replace(/\/+$/, '');
  if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
  return url.endsWith('/api/v1') ? url : `${url}/api/v1`;
}

/** Plain HTTP only in development: in production the key must not travel in clear text. */
export function insecureUrl(apiUrl: string): boolean {
  return !__DEV__ && apiUrl.toLowerCase().startsWith('http://');
}

async function send(url: string, init: RequestInit): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export async function request<T>(
  apiUrl: string,
  key: string | null,
  method: Method,
  path: string,
  body?: unknown,
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (key) headers.Authorization = `Bearer ${key}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (method !== 'GET') headers['Idempotency-Key'] = Crypto.randomUUID();
  const init: RequestInit = { method, headers, body: body === undefined ? undefined : JSON.stringify(body) };

  let response: Response | null = null;
  for (let attempt = 0; attempt <= RETRIES && response === null; attempt++) {
    try {
      response = await send(apiUrl + path, init);
    } catch {
      // Same Idempotency-Key on the retry, so a request that did arrive isn't done twice.
      if (attempt < RETRIES) await new Promise((resolve) => setTimeout(resolve, 600 * (attempt + 1)));
    }
  }
  if (response === null) {
    throw new ApiError(0, 'offline', 'Could not reach the server. Check the connection and try again.');
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = data?.error ?? {};
    throw new ApiError(response.status, error.code ?? 'error', error.message ?? `Error ${response.status}`, error.details);
  }
  return data as T;
}

/** The API of one signed-in phone. */
export function apiFor(apiUrl: string, key: string) {
  const call = <T>(method: Method, path: string, body?: unknown) => request<T>(apiUrl, key, method, path, body);
  const session = (id: string) => `/inventory-sessions/${encodeURIComponent(id)}`;
  return {
    me: () => call<Me>('GET', '/me'),
    signOut: () => call<void>('POST', '/auth/sign-out'),
    sessions: (status: InventorySession['status']) =>
      call<Schemas['InventorySessionList']>('GET', `/inventory-sessions?status=${status}`),
    session: (id: string) => call<InventorySession>('GET', session(id)),
    sessionAssets: (id: string) => call<Schemas['SessionAssets']>('GET', `${session(id)}/assets`),
    start: (id: string) => call<InventorySession>('POST', `${session(id)}/start`),
    count: (id: string, body: CountIn) => call<CountResult>('POST', `${session(id)}/counts`, body),
    setLocation: (id: string, locationId: string | null) =>
      call<InventorySession>('PUT', `${session(id)}/active-location`, { location_id: locationId }),
    noteUnknownCode: (id: string, code: string, note = '') =>
      call<UnknownCode>('POST', `${session(id)}/unknown-codes`, { code, note }),
    locations: () => call<Schemas['LocationList']>('GET', '/locations'),
  };
}

export type Api = ReturnType<typeof apiFor>;

export function signIn(apiUrl: string, email: string, password: string, deviceName: string) {
  return request<SignInResult>(apiUrl, null, 'POST', '/auth/sign-in', {
    email,
    password,
    device_name: deviceName,
  });
}
