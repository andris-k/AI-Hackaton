/**
 * Scanning: point the camera at labels. Each asset label counts one at the
 * active location; a location label switches the location. Codes that match
 * nothing can be noted for an administrator.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import * as Haptics from 'expo-haptics';
import { Stack, router, useIsFocused, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { ApiError, type CountResult } from '@/api/client';
import { sessionTitle } from '@/api/format';
import { useApi } from '@/auth/auth-context';
import { Scanner } from '@/components/scanner';
import { Button, styles as ui } from '@/components/ui';
import { colors, radius } from '@/theme';

type Outcome =
  | { kind: 'counted'; result: CountResult }
  | { kind: 'location'; result: CountResult }
  | { kind: 'unknown'; code: string; message: string; noted?: boolean }
  | { kind: 'error'; message: string };

const TONE = { counted: colors.accent, location: colors.accent, unknown: colors.danger, error: colors.danger };

export default function ScanningScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const focused = useIsFocused();
  const [torch, setTorch] = useState(false);
  const [typed, setTyped] = useState('');
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const session = useQuery({ queryKey: ['session', id], queryFn: () => api.session(id) });
  const assets = useQuery({ queryKey: ['session', id, 'assets'], queryFn: () => api.sessionAssets(id) });
  const here = assets.data?.items.filter((a) => a.registered_here) ?? [];
  const countedHere = here.filter((a) => a.counted_here > 0).length;

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['session', id] });
  };

  const count = useMutation({
    mutationFn: (body: { code: string; delta?: number }) => api.count(id, body),
    onSuccess: (result) => {
      if (result.result === 'location_changed') {
        setOutcome({ kind: 'location', result });
        Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success);
      } else {
        setOutcome({ kind: 'counted', result });
        Haptics.notificationAsync(
          result.found_elsewhere ? Haptics.NotificationFeedbackType.Warning : Haptics.NotificationFeedbackType.Success,
        );
      }
      refresh();
    },
    onError: (e, body) => {
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Error);
      if (e instanceof ApiError && e.code === 'asset_not_found') {
        setOutcome({ kind: 'unknown', code: body.code, message: "This code isn't in the register." });
      } else {
        setOutcome({ kind: 'error', message: e instanceof ApiError ? e.message : String(e) });
      }
    },
  });

  const note = useMutation({
    mutationFn: (code: string) => api.noteUnknownCode(id, code),
    onSuccess: (noted) =>
      setOutcome({ kind: 'unknown', code: noted.code, noted: true, message: `Noted (${noted.times}×) for an administrator.` }),
    onError: (e) => setOutcome({ kind: 'error', message: e instanceof ApiError ? e.message : String(e) }),
  });

  const scan = (code: string) => count.mutate({ code });
  const submitTyped = () => {
    if (typed.trim()) {
      scan(typed.trim());
      setTyped('');
    }
  };
  const undo = (assetId: string) => count.mutate({ code: assetId, delta: -1 });

  const location = session.data?.location?.name ?? 'No location';
  return (
    <SafeAreaView edges={['bottom']} style={{ flex: 1 }}>
      <Stack.Screen options={{ title: session.data ? sessionTitle(session.data) : 'Scanning' }} />
      <KeyboardAvoidingView style={styles.screen} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <View style={styles.locationRow}>
          <View style={{ flex: 1 }}>
            <Text style={ui.sub}>Counting at</Text>
            <Text style={ui.title}>{location}</Text>
          </View>
          <Text style={ui.sub}>
            {countedHere} / {here.length} here
          </Text>
        </View>

        <View style={{ flex: 1 }}>
          {/* Only one camera may run at a time: unmount it when another screen is on top. */}
          {focused ? (
            <Scanner onScan={scan} active={!count.isPending && !note.isPending} torch={torch} hint="Point at a QR code or barcode" />
          ) : (
            <View style={{ flex: 1 }} />
          )}
        </View>

        {outcome ? <OutcomeCard outcome={outcome} onUndo={undo} onNote={(code) => note.mutate(code)} busy={note.isPending} /> : null}

        <View style={styles.typeRow}>
          <TextInput
            accessibilityLabel="Type a code"
            placeholder="Type a code or short id"
            placeholderTextColor={colors.muted}
            value={typed}
            onChangeText={setTyped}
            onSubmitEditing={submitTyped}
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="done"
            style={[ui.input, { flex: 1 }]}
          />
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={torch ? 'Turn the torch off' : 'Turn the torch on'}
            onPress={() => setTorch((on) => !on)}
            style={[styles.iconButton, torch && { backgroundColor: colors.accent }]}>
            <Text style={{ color: torch ? colors.onAccent : colors.text, fontWeight: '700' }}>Torch</Text>
          </Pressable>
        </View>
        <Button
          title="Change location"
          kind="secondary"
          onPress={() => router.push({ pathname: '/session/[id]/location', params: { id } })}
        />
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function OutcomeCard({
  outcome,
  onUndo,
  onNote,
  busy,
}: {
  outcome: Outcome;
  onUndo: (assetId: string) => void;
  onNote: (code: string) => void;
  busy: boolean;
}) {
  const elsewhere = outcome.kind === 'counted' && outcome.result.found_elsewhere;
  const tone = elsewhere ? colors.warning : TONE[outcome.kind];
  return (
    <View accessibilityLiveRegion="polite" style={[styles.outcome, { borderColor: tone }]}>
      {outcome.kind === 'counted' && outcome.result.asset ? (
        <>
          <Text style={ui.title}>{outcome.result.asset.name}</Text>
          <Text style={[ui.sub, elsewhere && { color: colors.warning }]}>
            {elsewhere
              ? `Found here, registered at ${outcome.result.asset.registered_location?.name ?? 'no location'}`
              : `Counted ${outcome.result.asset.counted} of ${outcome.result.asset.expected}`}
          </Text>
          <View style={styles.actions}>
            <Button title="Undo" kind="secondary" onPress={() => onUndo(outcome.result.asset!.asset_id)} />
          </View>
        </>
      ) : null}
      {outcome.kind === 'location' ? <Text style={ui.title}>{outcome.result.message}</Text> : null}
      {outcome.kind === 'unknown' ? (
        <>
          <Text style={[ui.title, { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }) }]}>{outcome.code}</Text>
          <Text style={ui.sub}>{outcome.message}</Text>
          {!outcome.noted ? (
            <View style={styles.actions}>
              <Button title="Note as unknown code" busy={busy} onPress={() => onNote(outcome.code)} />
            </View>
          ) : null}
        </>
      ) : null}
      {outcome.kind === 'error' ? <Text style={[ui.title, { color: colors.danger }]}>{outcome.message}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, padding: 16, gap: 12 },
  locationRow: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  outcome: { backgroundColor: colors.surface, borderRadius: radius.medium, borderWidth: 2, padding: 14, gap: 4 },
  actions: { flexDirection: 'row', gap: 8, marginTop: 8 },
  typeRow: { flexDirection: 'row', gap: 8 },
  iconButton: {
    minWidth: 64,
    minHeight: 48,
    borderRadius: radius.small,
    backgroundColor: colors.surface,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 12,
  },
});
