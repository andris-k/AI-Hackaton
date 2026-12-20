# Fixed assets inventory: phone app

An [Expo](https://expo.dev) (React Native, TypeScript) app for counting inventory
sessions with the phone's camera. It talks to the server's public API (`/api/v1`).
The design is the "scan-first" mockup: dark, with the camera filling the screen.

## What it does

- **Sign in** with your own account (server address, email, password, name of the
  phone). Counts then carry your name. Or, on a shared scanner, scan the QR code an
  administrator shows when creating an API key.
- **Sessions**: those in progress, and planned ones to start.
- **Scanning**: each asset label counts one at the active location, with Undo. An
  asset registered elsewhere is marked "found here, registered at …". A location
  label switches the location. A code that matches no asset can be noted for an
  administrator. Codes can also be typed (the short id on the label). Torch on/off.
- **Change location**: pick from the list, or scan the label on the door.
- **Sign out** revokes the phone's key on the server.

The key is kept in the phone's secure storage. Every change is sent with an
`Idempotency-Key` and resent with the same key when the connection drops, so a
retry never counts an asset twice.

Not done yet: counting quantities (+/−, "not found"), the session progress and
complete screens, and an offline queue for counts made without a connection.

## Run it

Needs [Node.js](https://nodejs.org) (LTS). From this folder:

```bash
npm install
npx expo start
```

Open the app with **Expo Go** on a phone in the same network (scan the QR code in
the terminal), or press `a` for an Android emulator. Sign in with the server's
address as the phone reaches it, e.g. `http://192.168.1.20:8000` while developing.
Development builds accept `http://`; release builds require `https://`, as the
server does in production.

## Project layout

```
src/
  app/                      screens (Expo Router: every file is a route)
    _layout.tsx             signed in → (app), else sign-in
    sign-in.tsx
    (app)/index.tsx         sessions
    (app)/session/[id]/     scanning (index.tsx) and change location (location.tsx)
  api/client.ts             API calls, errors, retries with Idempotency-Key
  api/schema.d.ts           API types, generated from openapi.json
  auth/auth-context.tsx     sign-in state, kept in secure storage
  components/               scanner (camera), buttons, fields
  theme.ts                  colors
```

## When the API changes

The types come from the server's API description. After changing the API, from
the repository root:

```bash
python -m scripts.export_openapi        # writes mobile/src/api/openapi.json
cd mobile && npm run api:types           # regenerates src/api/schema.d.ts
```

A test on the server side fails until `openapi.json` is current.

## Checks

```bash
npm run typecheck
npm run lint
npx expo-doctor
```

CI runs the type-check and lint on every push.

## Building for phones

Use [EAS Build](https://docs.expo.dev/build/introduction/) (`npx eas-cli@latest build`):
Android through the Play internal track or an APK, iPhone through TestFlight. The
camera works in Expo Go during development; release builds need EAS.
