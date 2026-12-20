/**
 * Connect this phone: sign in with your own account (counts carry your name),
 * or scan the QR code an administrator shows when creating an API key.
 */
import * as Device from 'expo-device';
import { useState } from 'react';
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { ApiError, apiUrlFrom, insecureUrl } from '@/api/client';
import { useAuth } from '@/auth/auth-context';
import { Scanner } from '@/components/scanner';
import { Button, Field, Message, Screen } from '@/components/ui';
import { colors } from '@/theme';

/** What the QR code on the API keys page holds: {"api_url": ..., "key": ...}. */
function readConnectCode(code: string): { apiUrl: string; key: string } | null {
  try {
    const data = JSON.parse(code);
    if (typeof data?.api_url === 'string' && typeof data?.key === 'string' && data.key.startsWith('fais_')) {
      return { apiUrl: data.api_url, key: data.key };
    }
  } catch {
    // Not a connect code.
  }
  return null;
}

export default function SignInScreen() {
  const { signIn, connectWithKey } = useAuth();
  const [address, setAddress] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [deviceName, setDeviceName] = useState(Device.deviceName ?? 'Phone');
  const [scanning, setScanning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Something went wrong. Try again.');
    } finally {
      setBusy(false);
    }
  };

  const submit = () => {
    const apiUrl = apiUrlFrom(address);
    if (!address.trim() || !email.trim() || !password) {
      setError('Enter the server address, your email and your password.');
      return;
    }
    if (insecureUrl(apiUrl)) {
      setError('Use the https:// address of the server.');
      return;
    }
    run(() => signIn(apiUrl, email.trim(), password, deviceName.trim() || 'Phone'));
  };

  const onConnectCode = (code: string) => {
    const connect = readConnectCode(code);
    if (!connect) {
      setError("That isn't an API key's QR code. Ask an administrator to create a key and show its QR code.");
      return;
    }
    setScanning(false);
    run(() => connectWithKey(connect.apiUrl, connect.key));
  };

  return (
    <Screen>
      <SafeAreaView style={{ flex: 1 }}>
        <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
          <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
            <Text accessibilityRole="header" style={styles.heading}>
              Connect this phone to your inventory
            </Text>

            {scanning ? (
              <View style={{ height: 320, gap: 12 }}>
                <Scanner onScan={onConnectCode} active={!busy} hint="Scan the key's QR code" />
                <Button title="Cancel" kind="secondary" onPress={() => setScanning(false)} />
              </View>
            ) : (
              <>
                <Field
                  label="Server address"
                  value={address}
                  onChangeText={setAddress}
                  placeholder="assets.example.com"
                  keyboardType="url"
                  textContentType="URL"
                />
                <Field
                  label="Email"
                  value={email}
                  onChangeText={setEmail}
                  keyboardType="email-address"
                  textContentType="username"
                  autoComplete="email"
                />
                <Field
                  label="Password"
                  value={password}
                  onChangeText={setPassword}
                  secureTextEntry
                  textContentType="password"
                  autoComplete="current-password"
                  onSubmitEditing={submit}
                />
                <Field label="Name of this phone" value={deviceName} onChangeText={setDeviceName} autoCapitalize="sentences" />
                {error ? <Message text={error} /> : null}
                <Button title="Sign in" onPress={submit} busy={busy} />

                <Text style={styles.or}>or, on a shared scanner</Text>
                <Button title="Scan an API key's QR code" kind="secondary" onPress={() => setScanning(true)} />
                <Message
                  kind="info"
                  text="Administrators show the QR code when creating a key on the API keys page. Counts are then recorded under the key's name instead of yours."
                />
              </>
            )}
            {scanning && error ? <Message text={error} /> : null}
          </ScrollView>
        </KeyboardAvoidingView>
      </SafeAreaView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  content: { padding: 24, gap: 16 },
  heading: { color: colors.text, fontSize: 28, fontWeight: '700', lineHeight: 34, marginTop: 24, marginBottom: 8 },
  or: { color: colors.muted, fontSize: 13, textAlign: 'center', marginTop: 12 },
});
